import { spawn } from "node:child_process";
import { readFileSync } from "node:fs";
import { homedir } from "node:os";
import { delimiter, join } from "node:path";

import {
	isToolCallEventType,
	type BeforeAgentStartEvent,
	type ExtensionAPI,
	type ToolResultEvent,
} from "@earendil-works/pi-coding-agent";

type BridgeInput = {
	event_type: "tool_call" | "tool_result" | "stop" | "managed_context";
	cwd: string;
	event: unknown;
};

type PiStopReason = "pending" | "stop" | "length" | "toolUse" | "error" | "aborted";

type BridgeResponse =
	| { action: "allow" }
	| { action: "block"; reason?: string }
	| { action: "context"; messages?: string[] }
	| { action: "follow_up"; reasons: string[] }
	| { action: "managed_context"; instructions: string };

function claudeStopReason(stopReason: PiStopReason | string): string {
	switch (stopReason) {
		case "pending": return "pending";
		case "stop": return "end_turn";
		case "length": return "end_turn";
		case "toolUse": return "tool_use";
		case "error": return "error";
		case "aborted": return "aborted";
		default: return "end_turn";
	}
}

function bridgePath(): string {
	return join(homedir(), ".local", "bin", "pi-claude-hook-bridge");
}

function isStringArray(value: unknown): value is string[] {
	return Array.isArray(value) && value.every((item) => typeof item === "string");
}

function parseBridgeResponse(stdout: string): BridgeResponse {
	const parsed: unknown = JSON.parse(stdout || "{}");
	if (!parsed || typeof parsed !== "object" || !("action" in parsed)) {
		return { action: "allow" };
	}

	const response = parsed as Record<string, unknown>;
	if (response.action === "block") {
		return {
			action: "block",
			reason: typeof response.reason === "string" ? response.reason : undefined,
		};
	}
	if (response.action === "follow_up") {
		return { action: "follow_up", reasons: isStringArray(response.reasons) ? response.reasons : [] };
	}
	if (response.action === "managed_context") {
		return typeof response.instructions === "string" ? { action: "managed_context", instructions: response.instructions } : { action: "allow" };
	}
	if (response.action === "context") {
		return {
			action: "context",
			messages: isStringArray(response.messages) ? response.messages : [],
		};
	}
	return { action: "allow" };
}

async function runBridge(input: BridgeInput): Promise<BridgeResponse> {
	const child = spawn(bridgePath(), [], {
		stdio: ["pipe", "pipe", "pipe"],
	});

	const stdoutChunks: Buffer[] = [];
	const stderrChunks: Buffer[] = [];
	child.stdout.on("data", (chunk: Buffer) => stdoutChunks.push(chunk));
	child.stderr.on("data", (chunk: Buffer) => stderrChunks.push(chunk));

	const exitCode = await new Promise<number | null>((resolve, reject) => {
		child.once("error", reject);
		child.once("close", resolve);
		child.stdin.end(JSON.stringify(input));
	});

	const stdout = Buffer.concat(stdoutChunks).toString("utf8").trim();
	if (exitCode !== 0) {
		const stderr = Buffer.concat(stderrChunks).toString("utf8").trim();
		return {
			action: "block",
			reason: `Pi Claude hook bridge exited ${exitCode}${stderr ? `: ${stderr}` : ""}`,
		};
	}

	try {
		return parseBridgeResponse(stdout);
	} catch (error) {
		const message = error instanceof Error ? error.message : String(error);
		return {
			action: "block",
			reason: `Pi Claude hook bridge returned invalid JSON: ${message}`,
		};
	}
}

function textContent(text: string): { type: "text"; text: string } {
	return { type: "text", text };
}

async function handleToolResult(event: ToolResultEvent, cwd: string) {
	const response = await runBridge({
		event_type: "tool_result",
		cwd,
		event,
	});
	if (response.action !== "context" || !response.messages?.length) {
		return undefined;
	}

	return {
		content: [...event.content, ...response.messages.map(textContent)],
	};
}

const claudeInstructionsPath = join(homedir(), "CLAUDE.md");

// Edits prompt sections instead of returning `systemPrompt`: a returned prompt replaces the leading
// system message on every request, so any later skill or instruction change would miss the prompt cache.
async function addClaudeInstructions({ systemPromptOptions }: BeforeAgentStartEvent): Promise<void> {
	let managed: BridgeResponse;
	try {
		managed = await runBridge({ event_type: "managed_context", cwd: process.cwd(), event: {} });
	} catch {
		managed = { action: "allow" };
	}
	if (managed.action === "managed_context") {
		systemPromptOptions.sections.managed_instructions = managed.instructions;
	}

	if (systemPromptOptions.contextFiles.some((file) => file.path === claudeInstructionsPath)) return;
	try {
		const content = readFileSync(claudeInstructionsPath, "utf8");
		systemPromptOptions.contextFiles.push({ path: claudeInstructionsPath, content });
	} catch {
		// The home instructions are optional.
	}
}

export default function (pi: ExtensionAPI) {
	// Agent shells get a gh that picks the account per call; interactive shells keep the real gh.
	const agentBin = join(homedir(), ".local", "share", "agent-bin");
	const path = process.env.PATH ?? "";
	if (!path.split(delimiter).includes(agentBin)) process.env.PATH = [agentBin, path].filter(Boolean).join(delimiter);
	// A Stop-hook follow-up re-enters as a prompt of the run it triggers, so the run's own messages
	// identify the recursion. A follow-up that was cancelled or never delivered simply never appears.
	let lastFollowUpText: string | undefined;
	pi.on("resources_discover", (event) => ({
		skillPaths: [
			join(homedir(), ".claude", "skills"),
			join(event.cwd, ".claude", "skills"),
		],
	}));

	pi.on("tool_call", async (event, ctx) => {
		// File edits go through the bridge too, so Claude file hooks (for example content guards) apply in Pi.
		if (!isToolCallEventType("bash", event) && !isToolCallEventType("edit", event) && !isToolCallEventType("write", event)) {
			return undefined;
		}

		const response = await runBridge({
			event_type: "tool_call",
			cwd: ctx.cwd,
			event,
		});
		if (response.action !== "block") {
			return undefined;
		}

		return {
			block: true,
			reason: response.reason ?? "Blocked by Claude-compatible Pi hook bridge",
		};
	});

	pi.on("before_agent_start", addClaudeInstructions);

	pi.on("tool_result", async (event, ctx) => handleToolResult(event, ctx.cwd));

	pi.on("agent_end", async (event, ctx) => {
		const textOf = (candidate: (typeof event.messages)[number]) => {
			if (!("content" in candidate)) return "";
			if (typeof candidate.content === "string") return candidate.content;
			return candidate.content.filter((block) => block.type === "text").map((block) => block.text).join("\n");
		};
		const message = [...event.messages].reverse().find((candidate) => candidate.role === "assistant");
		if (!message) return undefined;
		const text = textOf(message);
		const sessionId = ctx.sessionManager.getSessionId();
		let response: BridgeResponse;
		try {
			const stopReason = claudeStopReason(message.stopReason);
			const stopHookActive = event.messages.some((candidate) => candidate.role === "user" && textOf(candidate) === lastFollowUpText);
			response = await runBridge({
				event_type: "stop",
				cwd: ctx.cwd,
				event: { last_assistant_message: text, stop_reason: stopReason, stop_hook_active: stopHookActive, cwd: ctx.cwd, working_directory: ctx.cwd, session_id: sessionId, conversation_id: sessionId, workspace_roots: [ctx.cwd] },
			});
		} catch (error) {
			const reason = error instanceof Error ? error.message : String(error);
			response = { action: "block", reason: `Pi Claude hook bridge failed: ${reason}` };
		}
		const reasons = response.action === "follow_up"
			? response.reasons
			: response.action === "block"
				? [response.reason ?? "Blocked by Claude-compatible Pi hook bridge"]
				: [];
		if (!reasons.length) return undefined;
		lastFollowUpText = `Address all Stop-hook feedback by continuing the prior task:\n${reasons.map((reason) => `- ${reason}`).join("\n")}`;
		pi.sendUserMessage(lastFollowUpText, { deliverAs: "followUp" });
		return undefined;
	});
}
