import contextlib
import importlib.util
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).parent
SCRIPT = next(p for p in (HERE / "handoff.py", HERE / "executable_handoff.py") if p.exists())
spec = importlib.util.spec_from_file_location("handoff", SCRIPT)
handoff = importlib.util.module_from_spec(spec)
spec.loader.exec_module(handoff)


class SubmitTest(unittest.TestCase):
    def submit(self, *replies):
        results = [subprocess.CompletedProcess([], 0, reply, "") for reply in replies]
        with mock.patch.object(handoff, "nvim_socket", return_value=Path("/socket")), \
                mock.patch.object(handoff.time, "sleep"), \
                mock.patch.object(handoff, "run", side_effect=results) as run:
            try:
                return handoff.submit("w1:p1", Path("/handoff.md"), 5), run.call_count
            except handoff.HandoffError as error:
                return error, run.call_count

    def test_retries_only_while_the_session_is_not_ready(self):
        self.assertEqual(self.submit("wait: no ready agentic session", "ok: abc"), ("abc", 2))

    def test_unclear_reply_is_never_resubmitted(self):
        # Terminal codes once hid the "ok", and the retry loop sent the handoff every second.
        error, calls = self.submit("\x1b[?69;2$yok: abc", "ok: abc")
        self.assertIsInstance(error, handoff.HandoffError)
        self.assertEqual(calls, 1)


class SessionTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for name in ("repo", "other"):
            (self.root / name).mkdir()
        patcher = mock.patch.multiple(handoff, SESSIONS=self.root / "sessions", PI_SESSIONS=self.root / "pi")
        patcher.start()
        self.addCleanup(patcher.stop)

    def session(self, name, cwd, updated, *records):
        folder = self.root / "sessions" / cwd
        folder.mkdir(parents=True, exist_ok=True)
        meta = {"session_id": name, "title": name, "starting_cwd": str(self.root / cwd), "updated_at": updated}
        (folder / f"{name}.meta.json").write_text(json.dumps(meta))
        (folder / f"{name}.jsonl").write_text("".join(json.dumps({"message": r}) + "\n" for r in records))

    def output(self, action, **args):
        with contextlib.redirect_stdout(io.StringIO()) as out, mock.patch.dict(os.environ, PI_SESSION_ID="current"):
            action(SimpleNamespace(**args))
        return out.getvalue()

    def test_find_excludes_the_current_session_and_other_repositories(self):
        prompt = {"type": "user", "text": "fix the tooltip"}
        self.session("current", "repo", 3, prompt)
        self.session("earlier", "repo", 1, prompt)
        self.session("unrelated", "other", 2, prompt)
        args = {"cwd": str(self.root / "repo"), "query": ["Tooltip"], "limit": 5}
        found = self.output(handoff.find, all=False, **args)
        self.assertIn("earlier", found)
        self.assertNotIn("current", found)
        self.assertNotIn("unrelated", found)
        self.assertIn("unrelated", self.output(handoff.find, all=True, **args))

    def test_show_prints_the_answer_without_progress_narration(self):
        self.session("s", "repo", 1, {"type": "user", "text": "go"}, {"type": "agent", "text": "checking"},
                     {"type": "tool_call"}, {"type": "agent", "text": "all "}, {"type": "agent", "text": "done"})
        shown = self.output(handoff.show, session="s", turns=3)
        self.assertIn("all done", shown)
        self.assertNotIn("checking", shown)


if __name__ == "__main__":
    unittest.main()
