import { readdirSync, readFileSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join } from "node:path";

import {
	CONFIG_DIR_NAME,
	getAgentDir,
	loadProjectContextFiles,
	loadSkills,
	type ExtensionAPI,
} from "@earendil-works/pi-coding-agent";

const RELOAD_COMMAND = "auto-reload";
const SCAN_INTERVAL_MS = 3_000;
// Pi rewrites settings.json itself (theme, last changelog), so only watch the keys people edit.
const WATCHED_SETTINGS = ["packages", "extensions", "skills", "prompts", "themes", "subagents"];

type ResourceSnapshot = {
	/** Resources that are safe to reload unattended. */
	reloadable: string;
	/** Executable code and settings: a half-finished edit could break a live session. */
	manual: string;
};

function readText(path: string): string | null {
	try {
		return readFileSync(path, "utf8");
	} catch {
		return null;
	}
}

function readFiles(directory: string, extension: RegExp): Array<[string, string | null]> {
	let names: string[];
	try {
		names = readdirSync(directory);
	} catch {
		return [];
	}
	return names
		.filter((name) => extension.test(name))
		.sort()
		.map((name) => [name, readText(join(directory, name))]);
}

function readWatchedSettings(path: string): unknown {
	const text = readText(path);
	if (text === null) return null;
	try {
		const settings: unknown = JSON.parse(text);
		if (settings === null || typeof settings !== "object") return null;
		return Object.entries(settings).filter(([key]) => WATCHED_SETTINGS.includes(key));
	} catch {
		return null;
	}
}

// Ordered like Pi's own discovery, because the first copy of a duplicated skill name wins.
function skillDirectories(cwd: string): string[] {
	const directories: string[] = [];
	for (let directory = cwd; ; directory = dirname(directory)) {
		directories.push(join(directory, ".agents", "skills"));
		if (directory === dirname(directory)) break;
	}
	directories.push(
		join(homedir(), ".agents", "skills"),
		// Added by claude-compat.ts.
		join(homedir(), ".claude", "skills"),
		join(cwd, ".claude", "skills"),
	);
	return directories;
}

// Polls through Pi's own loaders instead of fs.watch: recursive watches do not follow the symlinks
// that many skills are installed as, and this compares exactly what a reload would pick up.
function takeSnapshot(cwd: string): ResourceSnapshot {
	const agentDir = getAgentDir();
	const configDirectories = [agentDir, join(cwd, CONFIG_DIR_NAME)];
	const { skills } = loadSkills({ cwd, agentDir, skillPaths: skillDirectories(cwd), includeDefaults: true });
	return {
		reloadable: JSON.stringify([
			// Skill bodies are read on use, so only what the prompt advertises matters.
			skills.map((skill) => [skill.filePath, skill.name, skill.description, skill.disableModelInvocation]),
			loadProjectContextFiles({ cwd, agentDir }),
			configDirectories.map((directory) => [
				readFiles(join(directory, "prompts"), /\.md$/),
				["SYSTEM.md", "APPEND_SYSTEM.md", "mcp.json"].map((name) => readText(join(directory, name))),
			]),
			readText(join(agentDir, "keybindings.json")),
		]),
		// ponytail: top-level extension files only; scan subdirectories if multi-file extensions appear.
		manual: JSON.stringify(
			configDirectories.map((directory) => [
				readFiles(join(directory, "extensions"), /\.[jt]s$/),
				readWatchedSettings(join(directory, "settings.json")),
			]),
		),
	};
}

export default function (pi: ExtensionAPI) {
	// Extensions load before the other resources, so files edited while Pi is still loading them
	// differ from this snapshot and cause one more reload instead of being missed.
	const factoryCwd = process.cwd();
	const factorySnapshot = takeSnapshot(factoryCwd);
	let timer: NodeJS.Timeout | undefined;

	// Only command handlers may reload; event handlers would deadlock the runtime.
	pi.registerCommand(RELOAD_COMMAND, {
		description: "Reload changed skills, prompts, instructions, keybindings, and MCP servers",
		handler: async (_args, ctx) => {
			await ctx.waitForIdle();
			await ctx.reload();
		},
	});

	pi.on("session_start", (_event, ctx) => {
		// Print and JSON runs, including subagents, are too short-lived to benefit.
		if (!ctx.hasUI) return;
		const handled = ctx.cwd === factoryCwd ? { ...factorySnapshot } : takeSnapshot(ctx.cwd);
		let previous: ResourceSnapshot = handled;
		clearInterval(timer);
		timer = setInterval(() => {
			if (!ctx.isIdle()) return;
			const current = takeSnapshot(ctx.cwd);
			// Two equal scans in a row mean a burst of writes has finished.
			const settled = current.reloadable === previous.reloadable && current.manual === previous.manual;
			previous = current;
			if (!settled) return;

			if (current.manual !== handled.manual) {
				handled.manual = current.manual;
				ctx.ui.notify("Pi extensions or settings changed. Run /reload to load them.", "info");
			}
			if (current.reloadable !== handled.reloadable) {
				// Recorded before reloading so a failing reload is not retried on every scan.
				handled.reloadable = current.reloadable;
				pi.sendUserMessage(`/${RELOAD_COMMAND}`, { expandPromptTemplates: true });
			}
		}, SCAN_INTERVAL_MS);
		timer.unref();
	});

	pi.on("session_shutdown", () => clearInterval(timer));
}
