from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


BRIDGE = Path(__file__).parent / "dot_local/bin/executable_pi-claude-hook-bridge"
EXTENSION = Path(__file__).parent / "dot_pi/private_agent/extensions/claude-compat.ts"
REVIEWER = Path(__file__).parent / "dot_pi/private_agent/agents/reviewer.md"
PI_SETTINGS_TEMPLATE = Path(__file__).parent / ".chezmoitemplates/pi-settings.json"


class PiClaudeHookBridgeTest(unittest.TestCase):
    def test_pi_settings_registers_extension_for_rpc_processes(self) -> None:
        template = PI_SETTINGS_TEMPLATE.read_text(encoding="utf-8")
        settings = json.loads(template)
        self.assertEqual(settings["extensions"], ["~/.pi/agent/extensions/claude-compat.ts"])
        self.assertTrue(settings["quietStartup"])
        self.assertEqual(settings["packages"], ["npm:pi-web-access", "npm:pi-subagents"])
        self.assertEqual(settings["subagents"]["defaultModel"], "inherit")
        self.assertNotIn("defaultThinking", settings["subagents"])
        self.assertEqual(settings["subagents"]["agentScanDirs"], ["~/.claude/agents"])
        self.assertEqual(settings["subagents"]["agentOverrides"], {"reviewer": {"model": "inherit", "thinking": "medium"}})
        self.assertNotIn("defaultProvider", settings["subagents"])
        self.assertNotIn("/home/pcardenas", template)

    def test_reviewer_model_and_thinking_are_owned_by_settings(self) -> None:
        frontmatter = REVIEWER.read_text(encoding="utf-8").split("---", 2)[1]
        self.assertNotIn("model:", frontmatter)
        self.assertNotIn("thinking:", frontmatter)

    def test_extensions_strictly_typecheck_against_installed_pi(self) -> None:
        result = subprocess.run(
            ["tsc", "--noEmit", "--strict", "--skipLibCheck", "--target", "ES2022", "--module", "NodeNext", "--moduleResolution", "NodeNext", "--types", "node", EXTENSION.name, "auto-reload.ts"],
            cwd=EXTENSION.parent,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_claude_compat_does_not_register_fork_specific_agent_root_listener(self) -> None:
        source = EXTENSION.read_text(encoding="utf-8")
        self.assertNotIn('subagents:agents:request', source)
        self.assertNotIn('contributeClaudeAgentRoots', source)
        self.assertNotIn('type AgentRootRequest', source)

    def test_claude_compat_retains_resources_discover_skills_behavior(self) -> None:
        source = EXTENSION.read_text(encoding="utf-8")
        self.assertIn('pi.on("resources_discover"', source)
        self.assertIn('join(homedir(), ".claude", "skills")', source)
        self.assertIn('join(event.cwd, ".claude", "skills")', source)

    def test_claude_compat_reads_home_claude_instructions(self) -> None:
        source = EXTENSION.read_text(encoding="utf-8")
        self.assertIn('const claudeInstructionsPath = join(homedir(), "CLAUDE.md");', source)
        self.assertNotIn('join(homedir(), ".claude", "CLAUDE.md")', source)

    @staticmethod
    def _write_pi_host_stub(directory: Path) -> Path:
        """Stub the only runtime host export; Jiti still loads real extension source."""
        module = directory / "pi-coding-agent-host.cjs"
        module.write_text(
            "exports.isToolCallEventType = (toolName, event) => event.toolName === toolName;\n",
            encoding="utf-8",
        )
        return module

    def test_claude_compat_bridges_edit_tool_results(self) -> None:
        script = r'''const fs = require("node:fs");
const path = require("node:path");
const { createJiti } = require("jiti");
const jiti = createJiti(__filename, { alias: { "@earendil-works/pi-coding-agent": process.env.PI_TEST_HOST_MODULE } });
const extension = jiti(process.argv[2]);
const handlers = new Map();
const pi = { events: { on() {} }, on(name, fn) { handlers.set(name, fn); }, registerTool() {}, registerCommand() {}, registerEntryRenderer() {}, registerFlag() {}, registerMessageRenderer() {} };
extension.default(pi);
handlers.get("tool_result")({toolName:"edit", input:{path:"tracked.txt"}, content:[], isError:false}, {cwd:process.cwd()}).then(() => {
  console.log(fs.readFileSync(path.join(process.env.HOME, "bridge-input.json"), "utf8"));
});'''
        workspace = EXTENSION.parent
        with tempfile.TemporaryDirectory(dir=workspace) as temp_dir, tempfile.TemporaryDirectory() as home:
            host_module = self._write_pi_host_stub(Path(temp_dir))
            harness = Path(temp_dir) / "harness.cjs"
            harness.write_text(script, encoding="utf-8")
            bridge = Path(home) / ".local/bin/pi-claude-hook-bridge"
            bridge.parent.mkdir(parents=True)
            bridge.write_text(
                "#!/usr/bin/env python3\nimport json, os, sys\n"
                "payload=json.load(sys.stdin)\n"
                "open(os.path.join(os.environ['HOME'], 'bridge-input.json'), 'w').write(json.dumps(payload))\n"
                "print(json.dumps({'action':'allow'}))\n",
                encoding="utf-8",
            )
            bridge.chmod(0o755)
            try:
                result = subprocess.run(
                    ["node", str(harness), str(EXTENSION)],
                    cwd=workspace,
                    capture_output=True,
                    text=True,
                    env={**os.environ, "HOME": home, "PI_TEST_HOST_MODULE": str(host_module)},
                )
            finally:
                harness.unlink(missing_ok=True)
        if result.returncode != 0:
            self.fail(f"edit tool-result bridge failed (exit {result.returncode}):\\n{result.stderr}")
        payload = json.loads(result.stdout)
        self.assertEqual(payload["event_type"], "tool_result")
        self.assertEqual(
            payload["event"],
            {
                "toolName": "edit",
                "input": {"path": "tracked.txt"},
                "content": [],
                "isError": False,
            },
        )

    def test_claude_compat_blocks_file_tool_calls_through_bridge(self) -> None:
        script = r'''const fs = require("node:fs");
const path = require("node:path");
const { createJiti } = require("jiti");
const jiti = createJiti(__filename, { alias: { "@earendil-works/pi-coding-agent": process.env.PI_TEST_HOST_MODULE } });
const extension = jiti(process.argv[2]);
const handlers = new Map();
const pi = { events: { on() {} }, on(name, fn) { handlers.set(name, fn); }, registerTool() {}, registerCommand() {}, registerEntryRenderer() {}, registerFlag() {}, registerMessageRenderer() {} };
extension.default(pi);
(async () => {
  const results = [];
  for (const toolName of ["write", "edit", "read"]) results.push(await handlers.get("tool_call")({type:"tool_call", toolName, toolCallId:"1", input:{path:"x.txt"}}, {cwd:process.cwd()}) ?? null);
  console.log(JSON.stringify(results));
})();'''
        workspace = EXTENSION.parent
        with tempfile.TemporaryDirectory(dir=workspace) as temp_dir, tempfile.TemporaryDirectory() as home:
            host_module = self._write_pi_host_stub(Path(temp_dir))
            harness = Path(temp_dir) / "harness.cjs"
            harness.write_text(script, encoding="utf-8")
            bridge = Path(home) / ".local/bin/pi-claude-hook-bridge"
            bridge.parent.mkdir(parents=True)
            bridge.write_text(
                "#!/usr/bin/env python3\nimport json, os, sys\n"
                "payload=json.load(sys.stdin)\n"
                "print(json.dumps({'action':'block','reason':payload['event']['toolName']}))\n",
                encoding="utf-8",
            )
            bridge.chmod(0o755)
            try:
                result = subprocess.run(
                    ["node", str(harness), str(EXTENSION)],
                    cwd=workspace,
                    capture_output=True,
                    text=True,
                    env={**os.environ, "HOME": home, "PI_TEST_HOST_MODULE": str(host_module)},
                )
            finally:
                harness.unlink(missing_ok=True)
        if result.returncode != 0:
            self.fail(f"file tool-call bridge failed (exit {result.returncode}):\\n{result.stderr}")
        self.assertEqual(
            json.loads(result.stdout),
            [{"block": True, "reason": "write"}, {"block": True, "reason": "edit"}, None],
        )

    def _prompt_options_after_agent_start(self, bridge_body: str, *, instructions_loaded: bool = False) -> dict:
        """Run the real before_agent_start handler and return its result and mutated prompt options."""
        script = r'''const path = require("node:path");
const { createJiti } = require("jiti");
const jiti = createJiti(__filename, { alias: { "@earendil-works/pi-coding-agent": process.env.PI_TEST_HOST_MODULE } });
const handlers = new Map();
jiti(process.argv[2]).default({ on(name, fn) { handlers.set(name, fn); } });
const contextFiles = process.argv[3] === "loaded" ? [{path: path.join(process.env.HOME, "CLAUDE.md"), content: "home rules"}] : [];
const systemPromptOptions = { cwd: process.cwd(), contextFiles, sections: {} };
handlers.get("before_agent_start")({ systemPrompt: "base", systemPromptOptions }, { cwd: process.cwd() }).then((result) => {
  console.log(JSON.stringify({ result: result ?? null, systemPromptOptions }));
});'''
        workspace = EXTENSION.parent
        with tempfile.TemporaryDirectory(dir=workspace) as temp_dir, tempfile.TemporaryDirectory() as home:
            host_module = self._write_pi_host_stub(Path(temp_dir))
            harness = Path(temp_dir) / "harness.cjs"
            harness.write_text(script, encoding="utf-8")
            (Path(home) / "CLAUDE.md").write_text("home rules", encoding="utf-8")
            bridge = Path(home) / ".local/bin/pi-claude-hook-bridge"
            bridge.parent.mkdir(parents=True)
            bridge.write_text(f"#!/usr/bin/env python3\n{bridge_body}\n", encoding="utf-8")
            bridge.chmod(0o755)
            result = subprocess.run(
                ["node", str(harness), str(EXTENSION), "loaded" if instructions_loaded else "missing"],
                cwd=workspace,
                capture_output=True,
                text=True,
                env={**os.environ, "HOME": home, "PI_TEST_HOST_MODULE": str(host_module)},
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        observed = json.loads(result.stdout)
        # Returning systemPrompt forces the whole prompt, so every later change rewrites the cached prefix.
        self.assertIsNone(observed["result"])
        options = observed["systemPromptOptions"]
        self.assertEqual([file["content"] for file in options["contextFiles"]], ["home rules"])
        return options["sections"]

    MANAGED_BRIDGE = """print('{"action": "managed_context", "instructions": "managed rules"}')"""

    def test_claude_compat_adds_instructions_as_prompt_sections(self) -> None:
        sections = self._prompt_options_after_agent_start(self.MANAGED_BRIDGE)
        self.assertEqual(sections, {"managed_instructions": "managed rules"})

    def test_claude_compat_does_not_duplicate_loaded_home_instructions(self) -> None:
        sections = self._prompt_options_after_agent_start(self.MANAGED_BRIDGE, instructions_loaded=True)
        self.assertEqual(sections, {"managed_instructions": "managed rules"})

    def test_claude_compat_managed_context_failure_preserves_home_instructions(self) -> None:
        self.assertEqual(self._prompt_options_after_agent_start("raise SystemExit(3)"), {})

    def test_claude_stop_reason_maps_pi_stop_reasons(self) -> None:
        source = EXTENSION.read_text(encoding="utf-8")
        self.assertIn("function claudeStopReason", source)
        for pi_reason, claude_reason in (
            ("stop", "end_turn"),
            ("length", "end_turn"),
            ("toolUse", "tool_use"),
            ("error", "error"),
            ("aborted", "aborted"),
            ("pending", "pending"),
        ):
            self.assertIn(f'case "{pi_reason}": return "{claude_reason}";', source)

    def test_agent_end_stop_follow_up_sends_user_message(self) -> None:
        source = EXTENSION.read_text(encoding="utf-8")
        self.assertIn("lastFollowUpText = `Address all Stop-hook feedback by continuing the prior task:", source)
        self.assertIn('pi.sendUserMessage(lastFollowUpText, { deliverAs: "followUp" });', source)

    def _run_lifecycle(self, lifecycle: str) -> dict:
        """Drive the real extension's agent_end handler against a recording bridge.

        agentEnd(prompts) models one agent-loop run: Pi seeds newMessages with the run's prompt
        messages (agent-loop.js runAgentLoop), so a delivered follow-up appears as a user message.
        """
        script = r'''const fs = require("node:fs");
const path = require("node:path");
const { createJiti } = require("jiti");
const jiti = createJiti(__filename, { alias: { "@earendil-works/pi-coding-agent": process.env.PI_TEST_HOST_MODULE } });
const extension = jiti(process.argv[2]);
const handlers = new Map();
const sent = [];
const pi = { events: { on(name, fn) { handlers.set(name, fn); } }, on(name, fn) { handlers.set(name, fn); }, sendUserMessage(message, options) { sent.push({message, options}); }, registerTool() {}, registerCommand() {}, registerEntryRenderer() {}, registerFlag() {}, registerMessageRenderer() {} };
extension.default(pi);
const payloadsPath = path.join(process.env.HOME, "payloads.jsonl");
const bridge = path.join(process.env.HOME, ".local/bin/pi-claude-hook-bridge");
fs.mkdirSync(path.dirname(bridge), {recursive:true});
fs.writeFileSync(bridge, `#!/usr/bin/env python3
import json, sys
p = json.load(sys.stdin)
with open('${payloadsPath}', 'a') as f: f.write(json.dumps(p['event']) + '\\n')
print(json.dumps({'action': 'allow'} if p['event'].get('stop_hook_active') else {'action': 'follow_up', 'reasons': ['missing links']}))
`); fs.chmodSync(bridge, 0o755);
const assistant = {role:"assistant", stopReason:"stop", content:[{type:"text", text:"A sufficiently long response that does not contain any links and should trigger the stop hook feedback for testing."}]};
const userMessage = (text) => ({role:"user", content:[{type:"text", text}]});
const ctx = {cwd: process.cwd(), sessionManager:{getSessionId(){return "session-1";}}};
const agentEnd = (prompts = []) => handlers.get("agent_end")({messages:[...prompts, assistant]}, ctx);
const lastSentText = () => sent[sent.length - 1].message;
(async () => {
__LIFECYCLE__
const payloads = fs.existsSync(payloadsPath) ? fs.readFileSync(payloadsPath, "utf8").trim().split("\n").map(JSON.parse) : [];
console.log(JSON.stringify({sent, payloads}));
})();'''
        script = script.replace("__LIFECYCLE__", lifecycle)
        workspace = EXTENSION.parent
        with tempfile.TemporaryDirectory(dir=workspace) as temp_dir, tempfile.TemporaryDirectory() as home:
            host_module = self._write_pi_host_stub(Path(temp_dir))
            harness = Path(temp_dir) / "harness.cjs"
            harness.write_text(script, encoding="utf-8")
            try:
                result = subprocess.run(["node", str(harness), str(EXTENSION)], cwd=workspace, capture_output=True, text=True, env={**os.environ, "HOME": home, "PI_TEST_HOST_MODULE": str(host_module)})
            finally:
                harness.unlink(missing_ok=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_delivered_follow_up_run_is_marked_active_and_later_runs_are_not(self) -> None:
        observed = self._run_lifecycle(
            "await agentEnd(); await agentEnd([userMessage(lastSentText())]); await agentEnd();"
        )
        self.assertEqual([payload["stop_hook_active"] for payload in observed["payloads"]], [False, True, False])
        self.assertEqual(len(observed["sent"]), 2)

    def test_non_conversation_messages_do_not_interrupt_stop_hook_matching(self) -> None:
        observed = self._run_lifecycle(
            'await agentEnd(); await agentEnd([{role:"bashExecution", command:"pwd", output:"."}, userMessage(lastSentText())]);'
        )
        self.assertEqual([payload["stop_hook_active"] for payload in observed["payloads"]], [False, True])

    def test_string_user_content_marks_delivered_follow_up_active(self) -> None:
        observed = self._run_lifecycle(
            'await agentEnd(); await agentEnd([{role:"user", content:lastSentText()}]);'
        )
        self.assertEqual([payload["stop_hook_active"] for payload in observed["payloads"]], [False, True])

    def test_unrelated_extension_follow_up_does_not_mark_run_active(self) -> None:
        observed = self._run_lifecycle(
            'await agentEnd(); await agentEnd([userMessage("unrelated extension follow-up")]);'
        )
        self.assertEqual([payload["stop_hook_active"] for payload in observed["payloads"]], [False, False])

    def test_cancelled_follow_up_does_not_mark_later_run_active(self) -> None:
        observed = self._run_lifecycle("await agentEnd(); await agentEnd();")
        self.assertEqual([payload["stop_hook_active"] for payload in observed["payloads"]], [False, False])

    def test_real_stop_hook_blocks_normal_permits_active_then_blocks_later_normal(self) -> None:
        command = f"{sys.executable} {str(Path(__file__).parent / 'dot_claude/hooks/executable_stop_check_links.py')}"
        settings = {"hooks": {"Stop": [{"hooks": [{"command": command}]}]}}
        long_message = "A response with enough detail to exceed one hundred and twenty characters without including any URL or references heading, so the link hook should request a follow-up."
        self.assertEqual(self._run("stop", {"last_assistant_message": long_message, "stop_reason": "end_turn"}, settings)["action"], "follow_up")
        self.assertEqual(self._run("stop", {"last_assistant_message": long_message, "stop_reason": "end_turn", "stop_hook_active": True}, settings)["action"], "allow")
        self.assertEqual(self._run("stop", {"last_assistant_message": long_message, "stop_reason": "end_turn"}, settings)["action"], "follow_up")

    def test_agent_end_bridges_empty_text_with_session_context(self) -> None:
        source = EXTENSION.read_text(encoding="utf-8")
        self.assertNotIn('if (!text.trim()) return undefined;', source)
        self.assertIn("last_assistant_message: text", source)
        self.assertIn("session_id: sessionId", source)

    def test_real_link_hook_runs_from_absolute_source_path(self) -> None:
        command = f"{sys.executable} {str(Path(__file__).parent / 'dot_claude/hooks/executable_stop_check_links.py')}"
        settings = {"hooks": {"Stop": [{"hooks": [{"command": command}]}]}}
        long_message = "A response with enough detail to exceed one hundred and twenty characters without including any URL or references heading, so the link hook should request a follow-up."
        blocked = self._run("stop", {"last_assistant_message": long_message, "stop_reason": "end_turn"}, settings)
        self.assertEqual(blocked["action"], "follow_up")
        self.assertTrue(blocked["reasons"])

        allowed = self._run("stop", {"last_assistant_message": long_message + "\n\nKey References:", "stop_reason": "end_turn"}, settings)
        self.assertEqual(allowed, {"action": "allow"})

    def _run(
        self,
        event_type: str,
        event: dict[str, object],
        settings: dict[str, object],
        *,
        remote: dict[str, object] | str | None = None,
        endpoint: dict[str, object] | str | None = None,
    ) -> dict[str, object]:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / ".claude").mkdir()
            (root / ".claude/settings.json").write_text(json.dumps(settings), encoding="utf-8")
            if remote is not None:
                (root / ".claude/remote-settings.json").write_text(
                    remote if isinstance(remote, str) else json.dumps(remote), encoding="utf-8"
                )
            endpoint_path = root / "settings.json"
            if endpoint is not None:
                endpoint_path.write_text(
                    endpoint if isinstance(endpoint, str) else json.dumps(endpoint), encoding="utf-8"
                )
            env = {**os.environ, "HOME": str(root)}
            if endpoint is not None:
                env["PI_CLAUDE_MANAGED_SETTINGS_PATH"] = str(endpoint_path)
            result = subprocess.run(
                [sys.executable, str(BRIDGE)],
                input=json.dumps({"event_type": event_type, "event": event, "cwd": str(root)}),
                text=True,
                capture_output=True,
                check=True,
                env=env,
            )
            return json.loads(result.stdout)

    def test_pi_file_tools_reach_claude_file_hooks_with_claude_field_names(self) -> None:
        guard = (
            "import json, sys\n"
            "data = json.load(sys.stdin)['tool_input']\n"
            "texts = [data.get('content') or ''] + [e.get('new_string') or '' for e in data.get('edits', [])]\n"
            "blocked = data['file_path'].endswith('/guarded/file.txt') and any('forbidden' in t for t in texts)\n"
            "print(json.dumps({'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': 'deny' if blocked else 'allow', 'permissionDecisionReason': 'guarded'}}))\n"
        )
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / "guard.py"
            script.write_text(guard, encoding="utf-8")
            settings = {"hooks": {"PreToolUse": [{"matcher": "Edit|Write", "hooks": [{"command": f"{sys.executable} {script}"}]}]}}
            cases = (
                ({"toolName": "write", "input": {"path": "guarded/file.txt", "content": "forbidden"}}, "block"),
                ({"toolName": "edit", "input": {"path": "guarded/file.txt", "edits": [{"oldText": "a", "newText": "forbidden"}]}}, "block"),
                ({"toolName": "edit", "input": {"path": "guarded/file.txt", "edits": [{"oldText": "forbidden", "newText": "fine"}]}}, "allow"),
                ({"toolName": "write", "input": {"path": "other.txt", "content": "forbidden"}}, "allow"),
            )
            for event, expected in cases:
                with self.subTest(event=event):
                    self.assertEqual(self._run("tool_call", event, settings)["action"], expected)

    def test_managed_hooks_run_endpoint_then_remote_then_user(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "runs"
            script = "from pathlib import Path; import sys; Path(sys.argv[1]).open('a').write(sys.argv[2]+'\\n')"
            def command(label: str) -> str:
                return f"{sys.executable} -c {json.dumps(script)} {marker} {label}"
            def make(label: str) -> dict:
                return {"hooks": [{"command": command(label)}]}
            response = self._run("tool_call", {"toolName": "bash", "input": {}}, {"hooks": {"PreToolUse": [{"matcher": ".*", "hooks": make("user")["hooks"]}]}}, remote={"hooks": {"PreToolUse": [{"matcher": ".*", "hooks": make("remote")["hooks"]}]}}, endpoint={"hooks": {"PreToolUse": [{"matcher": ".*", "hooks": make("endpoint")["hooks"]}]}})
            self.assertEqual(response, {"action": "allow"})
            self.assertEqual(marker.read_text().splitlines(), ["endpoint", "remote", "user"])

    def test_endpoint_override_named_settings_json_is_managed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            endpoint = {"allowManagedHooksOnly": True, "hooks": {"PreToolUse": [{"matcher": ".*", "hooks": []}]}}
            user_marker = Path(directory) / "user"
            user_script = f"from pathlib import Path; Path('{user_marker}').write_text('ran')"
            user_command = f"{sys.executable} -c {json.dumps(user_script)}"
            user = {"hooks": {"PreToolUse": [{"matcher": ".*", "hooks": [{"command": user_command}]}]}}
            response = self._run("tool_call", {"toolName": "bash", "input": {}}, user, endpoint=endpoint)
            self.assertEqual(response, {"action": "allow"})
            self.assertFalse(user_marker.exists())

    def test_managed_hooks_only_skips_user_for_tools_and_stop(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            endpoint_marker = Path(directory) / "endpoint"
            user_marker = Path(directory) / "user"
            endpoint_script = "from pathlib import Path; Path('MARKER').write_text('ran')".replace('MARKER', str(endpoint_marker))
            user_script = "from pathlib import Path; Path('MARKER').write_text('ran')".replace('MARKER', str(user_marker))
            endpoint_command = f"{sys.executable} -c {json.dumps(endpoint_script)}"
            user_command = f"{sys.executable} -c {json.dumps(user_script)}"
            managed = {"allowManagedHooksOnly": True, "hooks": {"PreToolUse": [{"matcher": ".*", "hooks": [{"command": endpoint_command}]}], "Stop": [{"hooks": [{"command": endpoint_command}]}]}}
            user = {"hooks": {"PreToolUse": [{"matcher": ".*", "hooks": [{"command": user_command}]}], "Stop": [{"hooks": [{"command": user_command}]}]}}
            self._run("tool_call", {"toolName": "bash", "input": {}}, user, endpoint=managed)
            self.assertTrue(endpoint_marker.exists())
            self.assertFalse(user_marker.exists())
            self._run("stop", {"last_assistant_message": "x"}, user, endpoint=managed)
            self.assertFalse(user_marker.exists())

    def test_malformed_remote_does_not_hide_user_hooks(self) -> None:
        marker = Path(tempfile.gettempdir()) / f"pi-claude-{os.getpid()}"
        try:
            script = "from pathlib import Path; Path('MARKER').write_text('ran')".replace('MARKER', str(marker))
            command = f"{sys.executable} -c {json.dumps(script)}"
            self._run("tool_call", {"toolName": "bash", "input": {}}, {"hooks": {"PreToolUse": [{"matcher": ".*", "hooks": [{"command": command}]}]}}, remote="not json")
            self.assertTrue(marker.exists())
        finally:
            marker.unlink(missing_ok=True)

    def test_managed_context_prefers_endpoint_and_ignores_user(self) -> None:
        response = self._run("managed_context", {}, {"claudeMd": "user"}, remote={"claudeMd": "remote"}, endpoint={"claudeMd": "endpoint"})
        self.assertEqual(response, {"action": "managed_context", "instructions": "endpoint"})

    def test_managed_context_uses_remote_when_endpoint_empty(self) -> None:
        response = self._run("managed_context", {}, {}, remote={"claudeMd": "remote"}, endpoint={"claudeMd": ""})
        self.assertEqual(response, {"action": "managed_context", "instructions": "remote"})

    def test_managed_context_ignores_user_when_endpoint_absent_and_remote_has_no_claude_md(self) -> None:
        response = self._run("managed_context", {}, {"claudeMd": "user"}, remote={})
        self.assertEqual(response, {"action": "allow"})

    def test_stop_hook_receives_direct_context_and_follow_up(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "payload.json"
            script = "import json,sys; from pathlib import Path; Path(sys.argv[1]).write_text(sys.stdin.read()); print(json.dumps({'decision':'block','reason':'fix links'}))"
            command = f"{sys.executable} -c {json.dumps(script)} {marker}"
            response = self._run("stop", {"last_assistant_message": "answer", "session_id": "s1"}, {"hooks": {"Stop": [{"hooks": [{"command": command}]}]}})
            payload = json.loads(marker.read_text())
            self.assertEqual(payload["last_assistant_message"], "answer")
            self.assertEqual(payload["session_id"], "s1")
            self.assertEqual(payload["conversation_id"], "s1")
            self.assertEqual(payload["working_directory"], payload["cwd"])
            self.assertEqual(payload["workspace_roots"], [payload["cwd"]])
            self.assertEqual(response, {"action": "follow_up", "reasons": ["fix links"]})

    def test_stop_matcher_does_not_skip_configured_command(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "ran"
            command = f"python3 -c \"from pathlib import Path; Path('{marker}').write_text('ran')\""
            response = self._run("stop", {"last_assistant_message": "answer"}, {"hooks": {"Stop": [{"matcher": "NeverMatches", "hooks": [{"command": command}]}]}})
            self.assertTrue(marker.exists())
            self.assertEqual(response, {"action": "allow"})

    def test_stop_hooks_all_run_and_dedupe_reasons_in_order(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "runs"
            commands = []
            for reason in ("first", "first", "third"):
                script = "from pathlib import Path; import sys; Path(sys.argv[1]).open('a').write(sys.argv[2]+'\\n'); print('{\\\"decision\\\":\\\"block\\\",\\\"reason\\\":\\\"'+sys.argv[2]+'\\\"}')"
                commands.append(f"{sys.executable} -c {json.dumps(script)} {marker} {reason}")
            response = self._run("stop", {"last_assistant_message": "answer", "session_id": "s1"}, {"hooks": {"Stop": [{"hooks": [{"command": command}]} for command in commands]}})
            self.assertEqual(marker.read_text().splitlines(), ["first", "first", "third"])
            self.assertEqual(response, {"action": "follow_up", "reasons": ["first", "third"]})

    def test_stop_hook_failure_does_not_skip_later_hook(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "ran"
            failing = f"{sys.executable} -c {json.dumps('import sys; sys.exit(3)')}"
            later_script = "from pathlib import Path; import sys; Path(sys.argv[1]).write_text('later'); print('not json')"
            commands = [failing, f"{sys.executable} -c {json.dumps(later_script)} {marker}"]
            response = self._run("stop", {"last_assistant_message": "answer", "session_id": "s1"}, {"hooks": {"Stop": [{"hooks": [{"command": command}]} for command in commands]}})
            self.assertTrue(marker.exists())
            self.assertEqual(len(response["reasons"]), 2)

    def test_stop_non_object_json_is_visible_error_and_later_hooks_run(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "ran"
            command = f"python3 -c \"from pathlib import Path; Path('{marker}').write_text('ran')\""
            settings = {"hooks": {"Stop": [{"hooks": [{"command": "python3 -c 'print(42)'"}]}, {"hooks": [{"command": command}]}]}}
            response = self._run("stop", {"last_assistant_message": "answer"}, settings)
            self.assertTrue(marker.exists())
            self.assertEqual(len(response["reasons"]), 1)
            self.assertIn("non-object JSON", response["reasons"][0])


    def test_tool_call_runs_pretooluse_and_maps_deny_to_block(self) -> None:
        command = 'python3 -c "import json; print(json.dumps({\'hookSpecificOutput\': {\'permissionDecision\': \'deny\', \'permissionDecisionReason\': \'nope\'}}))"'
        response = self._run("tool_call", {"toolName": "bash", "input": {}}, {"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"command": command}]}]}})
        self.assertEqual(response, {"action": "block", "reason": "nope"})

    def test_tool_result_runs_posttooluse_and_maps_context(self) -> None:
        command = 'python3 -c "import json; print(json.dumps({\'hookSpecificOutput\': {\'additionalContext\': \'extra\'}}))"'
        response = self._run("tool_result", {"toolName": "bash", "content": []}, {"hooks": {"PostToolUse": [{"matcher": "Bash", "hooks": [{"command": command}]}]}})
        self.assertEqual(response, {"action": "context", "messages": ["extra"]})

    def test_stop_hooks_without_matchers_do_not_run_for_supported_events(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "marker"
            command = f"python3 -c \"from pathlib import Path; Path('{marker}').write_text('ran')\""
            settings = {"hooks": {"Stop": [{"hooks": [{"command": command}]}]}}
            for event_type, event in (("tool_call", {"toolName": "bash", "input": {}}), ("tool_result", {"toolName": "bash", "content": []})):
                response = self._run(event_type, event, settings)
                self.assertEqual(response, {"action": "allow"})
                self.assertFalse(marker.exists())


if __name__ == "__main__":
    unittest.main()
