from __future__ import annotations

import json
import os
import queue
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path


EXTENSION = Path(__file__).parent / "dot_pi/private_agent/extensions/auto-reload.ts"
SETTLE_SECONDS = 6
TIMEOUT_SECONDS = 25


def skill(description: str, body: str = "body") -> str:
    return f"---\nname: probe\ndescription: {description}\n---\n{body}\n"


class PiAutoReloadTest(unittest.TestCase):
    """Drive a real, offline Pi RPC process against a disposable home."""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        self.agent = self.home / ".pi/agent"
        self.skills = self.home / ".agents/skills"
        self.project = self.home / "project"
        self.project.mkdir()
        self.write(self.agent / "extensions/auto-reload.ts", EXTENSION.read_text(encoding="utf-8"))
        # Records each load, so a test can tell a reload from a refreshed listing.
        self.starts = self.home / "starts"
        self.write(
            self.agent / "extensions/recorder.ts",
            'import { appendFileSync } from "node:fs";\n'
            "export default (pi) => pi.on('session_start', (event) => "
            f"appendFileSync({json.dumps(str(self.starts))}, event.reason + '\\n'));\n",
        )
        self.write(self.skills / "probe/SKILL.md", skill("first"))
        # Pi ignores this duplicate, so it must not hide changes to the copy Pi uses.
        self.write(self.home / ".claude/skills/probe/SKILL.md", skill("shadowed"))
        self.process = subprocess.Popen(
            ["pi", "--mode", "rpc", "--no-session"],
            cwd=self.project,
            env={**os.environ, "HOME": str(self.home), "PI_CODING_AGENT_DIR": str(self.agent), "PI_OFFLINE": "1"},
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        self.addCleanup(self.stop)
        self.events: queue.Queue[dict] = queue.Queue()
        threading.Thread(target=self.read_events, daemon=True).start()
        self.assertEqual(self.command_descriptions()["skill:probe"], "first")

    def stop(self) -> None:
        self.process.kill()
        self.process.wait()
        for stream in (self.process.stdin, self.process.stdout):
            if stream:
                stream.close()

    def read_events(self) -> None:
        assert self.process.stdout
        try:
            for line in self.process.stdout:
                self.events.put(json.loads(line))
        except ValueError:
            pass

    @staticmethod
    def write(path: Path, text: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def wait_event(self, matches) -> dict:
        deadline = time.monotonic() + TIMEOUT_SECONDS
        while (remaining := deadline - time.monotonic()) > 0:
            try:
                event = self.events.get(timeout=remaining)
            except queue.Empty:
                break
            if matches(event):
                return event
        self.fail("timed out waiting for Pi")

    def command_descriptions(self) -> dict[str, str | None]:
        assert self.process.stdin
        self.process.stdin.write('{"id":"commands","type":"get_commands"}\n')
        self.process.stdin.flush()
        response = self.wait_event(lambda event: event.get("id") == "commands")
        return {command["name"]: command.get("description") for command in response["data"]["commands"]}

    def start_reasons(self) -> list[str]:
        return self.starts.read_text(encoding="utf-8").split()

    def wait_for_reload(self, count: int = 1) -> None:
        deadline = time.monotonic() + TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            if self.start_reasons() == ["startup"] + ["reload"] * count:
                return
            time.sleep(0.1)
        self.fail(f"expected {count} reload(s), saw {self.start_reasons()}")

    def test_changed_resources_reload_once_and_watching_continues(self) -> None:
        self.write(self.skills / "probe/SKILL.md", skill("second"))
        self.wait_for_reload()
        self.assertEqual(self.command_descriptions()["skill:probe"], "second")

        outside = self.home / "elsewhere/linked"
        self.write(outside / "SKILL.md", skill("linked").replace("name: probe", "name: linked"))
        (self.skills / "linked").symlink_to(outside)
        self.write(self.agent / "prompts/greet.md", "hello")
        self.wait_for_reload(2)
        commands = self.command_descriptions()
        self.assertEqual(commands["skill:linked"], "linked")
        self.assertIn("greet", commands)

        self.write(outside / "SKILL.md", skill("relinked").replace("name: probe", "name: linked"))
        self.wait_for_reload(3)
        self.assertEqual(self.command_descriptions()["skill:linked"], "relinked")

        (self.skills / "linked").unlink()
        self.write(self.project / "AGENTS.md", "project rules")
        self.wait_for_reload(4)
        self.assertNotIn("skill:linked", self.command_descriptions())

        time.sleep(SETTLE_SECONDS)
        self.assertEqual(len(self.start_reasons()), 5)

    def test_skill_body_edits_do_not_reload_and_extension_edits_only_notify(self) -> None:
        self.write(self.skills / "probe/SKILL.md", skill("first", "new body"))
        self.write(self.agent / "extensions/later.ts", "export default () => {};\n")
        notice = self.wait_event(lambda event: event.get("method") == "notify")
        self.assertIn("/reload", notice["message"])
        time.sleep(SETTLE_SECONDS)
        self.assertEqual(self.start_reasons(), ["startup"])


if __name__ == "__main__":
    unittest.main()
