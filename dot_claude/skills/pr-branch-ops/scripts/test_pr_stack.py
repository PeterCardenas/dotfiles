#!/usr/bin/env python3
"""Tests for pr_stack.py.

Pure determination logic is unit-tested; the push and worktree guards run
against a throwaway bare remote with real git (no gh/network needed).

Not given an `executable_` chezmoi prefix so it deploys as a plain file.
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

# Load from the source file next to this test so it exercises the change under
# review whether run from the chezmoi tree or the deployed ~/.claude copy.
_here = Path(__file__).resolve().parent
_script = next(
    p for p in (_here / "executable_pr_stack.py", _here / "pr_stack.py") if p.exists()
)
_spec = importlib.util.spec_from_file_location("pr_stack", _script)
assert _spec and _spec.loader
pr_stack = importlib.util.module_from_spec(_spec)
sys.modules["pr_stack"] = pr_stack  # dataclasses resolve annotations via sys.modules
_spec.loader.exec_module(pr_stack)

ME = "me@example.com"


def sh(*args: str, cwd: Path, email: str = ME) -> str:
    env = {
        **os.environ,
        "GIT_AUTHOR_EMAIL": email,
        "GIT_COMMITTER_EMAIL": email,
        "GIT_AUTHOR_NAME": "t",
        "GIT_COMMITTER_NAME": "t",
    }
    return subprocess.run(
        ["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True
    ).stdout.strip()


def pr(
    number: int, head: str, base: str, sha: str = "a" * 40, stack: int | None = 7
) -> "pr_stack.PullRequest":
    return pr_stack.PullRequest(
        number=number,
        head=head,
        base=base,
        head_sha=sha,
        is_draft=False,
        stack_number=stack,
    )


class DeterminationTests(unittest.TestCase):
    def test_wrong_account_is_not_reported_as_disabled(self) -> None:
        # Regression: a 404 on /stacks from the personal account was misread
        # as "stacked PRs not enabled" for work repos.
        self.assertEqual(pr_stack.classify_stacks_api(404, 404), "no-access")

    def test_visible_repo_without_stacks_is_disabled(self) -> None:
        self.assertEqual(pr_stack.classify_stacks_api(200, 404), "disabled")

    def test_visible_repo_with_stacks_is_enabled(self) -> None:
        self.assertEqual(pr_stack.classify_stacks_api(200, 200), "enabled")

    def test_repo_from_remote_url_forms(self) -> None:
        cases = {
            "alt-github.com:example-org/design-system.git": "example-org/design-system",
            "git@github.com:example-org/ai.git": "example-org/ai",
            "alt-github.com:example-org/service": "example-org/service",
            "https://github.com/github/gh-stack.git": "github/gh-stack",
            "ssh://git@github.com/owner/repo/": "owner/repo",
        }
        for url, expected in cases.items():
            with self.subTest(url=url):
                self.assertEqual(pr_stack.repo_from_remote_url(url), expected)

    def test_repo_from_unparseable_url_fails_with_usage(self) -> None:
        with self.assertRaises(pr_stack.Fail) as ctx:
            pr_stack.repo_from_remote_url("/srv/git/repo.git")
        self.assertEqual(ctx.exception.code, pr_stack.EXIT_USAGE)

    def test_parse_worktrees_maps_branch_to_owner(self) -> None:
        porcelain = "worktree /r/.bare\nbare\n\nworktree /r/a\nHEAD 1\nbranch refs/heads/feat/a\n\nworktree /r/d\nHEAD 2\ndetached\n"
        self.assertEqual(pr_stack.parse_worktrees(porcelain), {"feat/a": Path("/r/a")})


class VerifyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ctx = pr_stack.Ctx(
            remote="origin", env={}, gh_user="u", repo="o/r", trunk="main"
        )

    def layers(self, *prs: "pr_stack.PullRequest") -> "list[pr_stack.Layer]":
        return [pr_stack.Layer(p.head, p) for p in prs]

    def test_consistent_linked_stack_passes(self) -> None:
        layers = self.layers(pr(1, "a", "main"), pr(2, "b", "a"))
        self.assertEqual(
            pr_stack.verify_layers(
                self.ctx, layers, {"a": "a" * 40, "b": "a" * 40}, True
            ),
            [],
        )

    def test_wrong_base_and_stale_head_are_reported(self) -> None:
        layers = self.layers(pr(1, "a", "main"), pr(2, "b", "main"))
        problems = pr_stack.verify_layers(self.ctx, layers, {"a": "b" * 40}, False)
        self.assertEqual(len(problems), 2)
        self.assertIn("expected a", problems[1])
        self.assertIn("PR head", problems[0])

    def test_unlinked_stack_only_fails_when_linking_required(self) -> None:
        layers = self.layers(
            pr(1, "a", "main", stack=None), pr(2, "b", "a", stack=None)
        )
        self.assertEqual(pr_stack.verify_layers(self.ctx, layers, {}, False), [])
        self.assertEqual(len(pr_stack.verify_layers(self.ctx, layers, {}, True)), 1)


class GuardTests(unittest.TestCase):
    """Real git: origin (bare) + main clone with worktrees + a teammate clone."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.origin = self.tmp / "origin.git"
        sh("init", "-q", "--bare", "-b", "main", str(self.origin), cwd=self.tmp)
        self.repo = self.tmp / "repo"
        sh("clone", "-q", str(self.origin), str(self.repo), cwd=self.tmp)
        sh("config", "user.email", ME, cwd=self.repo)
        sh("commit", "-q", "--allow-empty", "-m", "root", cwd=self.repo)
        sh("push", "-q", "origin", "main", cwd=self.repo)
        for name in ("a", "b"):
            sh("switch", "-q", "-c", name, cwd=self.repo)
            (self.repo / f"{name}.txt").write_text(name)
            sh("add", ".", cwd=self.repo)
            sh("commit", "-q", "-m", name, cwd=self.repo)
        sh("push", "-q", "origin", "a", "b", cwd=self.repo)
        sh("switch", "-q", "main", cwd=self.repo)
        self.ctx = pr_stack.Ctx(
            remote="origin", env=dict(os.environ), gh_user="u", repo="o/r", trunk="main"
        )
        self.layers = [pr_stack.Layer("a", None), pr_stack.Layer("b", None)]
        self.prev = Path.cwd()
        os.chdir(self.repo)

    def tearDown(self) -> None:
        os.chdir(self.prev)
        subprocess.run(["rm", "-rf", str(self.tmp)], check=True)

    def teammate_pushes_to_b(self) -> None:
        other = self.tmp / "other"
        sh("clone", "-q", "-b", "b", str(self.origin), str(other), cwd=self.tmp)
        (other / "theirs.txt").write_text("theirs")
        sh("add", ".", cwd=other)
        sh("commit", "-q", "-m", "theirs", cwd=other, email="mate@example.com")
        sh("push", "-q", "origin", "b", cwd=other)
        sh("fetch", "-q", "origin", cwd=self.repo)

    def test_own_rewritten_history_is_allowed(self) -> None:
        sh("switch", "-q", "b", cwd=self.repo)
        sh("commit", "-q", "--amend", "-m", "b reworded", cwd=self.repo)
        pr_stack.guard_foreign(self.ctx, self.layers)

    def test_dropping_teammate_commit_is_refused(self) -> None:
        # Regression: the lease passed after our own fetch, so --allow-foreign
        # silently overwrote a teammate's commit during the e2e run.
        self.teammate_pushes_to_b()
        with self.assertRaises(pr_stack.Fail) as ctx:
            pr_stack.guard_foreign(self.ctx, self.layers)
        self.assertEqual(ctx.exception.code, pr_stack.EXIT_GUARD)
        self.assertIn("mate@example.com", str(ctx.exception))

    def test_incorporated_teammate_commit_is_allowed(self) -> None:
        self.teammate_pushes_to_b()
        sh("switch", "-q", "b", cwd=self.repo)
        sh("pull", "-q", "--rebase", "origin", "b", cwd=self.repo)
        pr_stack.guard_foreign(self.ctx, self.layers)

    def test_dirty_owning_worktree_blocks_restack(self) -> None:
        owner = self.tmp / "wt-a"
        sh("worktree", "add", "-q", str(owner), "a", cwd=self.repo)
        (owner / "a.txt").write_text("dirty")
        self.ctx.worktrees = pr_stack.parse_worktrees(
            sh("worktree", "list", "--porcelain", cwd=self.repo)
        )
        with self.assertRaises(pr_stack.Fail) as ctx:
            pr_stack.guard_clean_owners(self.ctx, ["a", "b"])
        self.assertIn(str(owner), str(ctx.exception))


class PushOrderTests(unittest.TestCase):
    """Fallback (no stacks API) push: record gh calls instead of hitting GitHub."""

    def setUp(self) -> None:
        self.ctx = pr_stack.Ctx(
            remote="origin", env={}, gh_user="u", repo="o/r", trunk="main"
        )
        self.ctx.stacks_api = "disabled"
        self.calls: list[str] = []
        self.remote_branches = {"main", "a"}
        self.prs = {"a": pr(1, "a", "old-base")}
        self.layers = [pr_stack.Layer("a", self.prs["a"]), pr_stack.Layer("b", None)]
        stubs = {
            "require_tracked": lambda ctx: self.layers,
            "git": lambda *args: "",
            "guard_foreign": lambda ctx, layers: None,
            "open_pr_for": lambda ctx, branch: self.prs.get(branch),
            "remote_branch_exists": lambda ctx, b: b in self.remote_branches,
            "gh_stack": self.fake_gh_stack,
            "run": self.fake_run,
            "cmd_verify": lambda ctx, args: 0,
        }
        for name, stub in stubs.items():
            patcher = unittest.mock.patch.object(pr_stack, name, stub, create=True)
            patcher.start()
            self.addCleanup(patcher.stop)

    def fake_gh_stack(self, ctx: object, *args: str) -> int:
        self.calls.append("push")
        self.remote_branches.add("b")
        return 0

    def fake_run(self, cmd: list[str], ctx: object = None, **_: object) -> None:
        self.calls.append(" ".join(cmd[1:3] + cmd[-2:]))
        if cmd[1:3] == ["pr", "edit"]:
            branch = next(b for b, p in self.prs.items() if str(p.number) == cmd[3])
            self.prs[branch] = pr(int(cmd[3]), branch, cmd[-1])

    def push(self) -> None:
        args = pr_stack.argparse.Namespace(drop_foreign=False)
        self.assertEqual(pr_stack.cmd_push(self.ctx, args), 0)

    def test_retargets_before_pushing(self) -> None:
        # Regression: pushing a rebased head while its PR still targeted the old
        # base put every trunk commit since that base in the diff, so GitHub
        # requested ~40 unrelated code owners before the retarget ran.
        self.push()
        self.assertEqual(
            self.calls, ["pr edit --base main", "push", "pr create --base a"]
        )

    def test_base_created_by_push_is_retargeted_after(self) -> None:
        self.prs["b"] = pr(2, "b", "main")
        self.prs["c"] = pr(3, "c", "main")
        self.layers.append(pr_stack.Layer("c", self.prs["c"]))
        self.push()
        self.assertLess(self.calls.index("push"), self.calls.index("pr edit --base b"))
        self.assertLess(
            self.calls.index("pr edit --base main"), self.calls.index("push")
        )

    def test_missing_pr_is_created_after_push(self) -> None:
        self.push()
        self.assertEqual(self.calls[-1], "pr create --base a")


if __name__ == "__main__":
    unittest.main()
