#!/usr/bin/env python3
"""Deterministic PR-stack operations on top of `gh stack` (github/gh-stack).

Exit codes:
  0 ok                      1 unexpected error        2 usage / not a stack
  3 rebase conflict         4 gh/API error            5 guard refused
  6 verification mismatch   9 repo unreachable with the resolved gh account
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Optional

# Reuse the hook's remote -> gh account mapping so the script and the gh hook
# never disagree about which account owns a repository. Works from both the
# chezmoi source tree (dot_claude/...) and the deployed tree (~/.claude/...).
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "hooks"))
from hook_context import gh_token_for_user, preferred_gh_user_for_remote  # noqa: E402

EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_CONFLICT, EXIT_API = 0, 1, 2, 3, 4
EXIT_GUARD, EXIT_MISMATCH, EXIT_NO_ACCESS = 5, 6, 9
GH_STACK_CONFLICT = 3

StacksApi = Literal["enabled", "disabled", "no-access"]


class Fail(Exception):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class PullRequest:
    number: int
    head: str
    base: str
    head_sha: str
    is_draft: bool
    stack_number: Optional[int]


@dataclass(frozen=True)
class Layer:
    branch: str
    pr: Optional[PullRequest]


@dataclass
class Ctx:
    remote: str
    env: dict[str, str]
    gh_user: str
    repo: str = ""
    trunk: str = ""
    stacks_api: StacksApi = "enabled"
    worktrees: dict[str, Path] = field(default_factory=dict)


# ---------------------------------------------------------------- processes


def run(
    cmd: list[str],
    ctx: Optional[Ctx] = None,
    cwd: Optional[Path] = None,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        cwd=cwd,
        env=ctx.env if ctx else None,
        stdin=subprocess.DEVNULL,
    )
    if check and result.returncode != 0:
        code = EXIT_API if cmd[0] == "gh" else EXIT_ERROR
        raise Fail(
            code,
            f"{' '.join(cmd)} failed ({result.returncode}): {result.stderr.strip()}",
        )
    return result


def git(*args: str, cwd: Optional[Path] = None) -> str:
    return run(["git", *args], cwd=cwd).stdout.strip()


def gh_json(ctx: Ctx, *args: str) -> object:
    return json.loads(run(["gh", *args], ctx).stdout or "null")


def gh_stack(ctx: Ctx, *args: str, cwd: Optional[Path] = None) -> int:
    """Run a gh stack command, streaming its output; returns its exit code."""
    print(f"$ gh stack {' '.join(args)}", file=sys.stderr)
    result = subprocess.run(
        ["gh", "stack", *args], env=ctx.env, cwd=cwd, stdin=subprocess.DEVNULL
    )
    return result.returncode


# ------------------------------------------------------------ determination


def classify_stacks_api(repo_status: int, stacks_status: int) -> StacksApi:
    """A 404 on /stacks only means 'disabled' if the repo itself is visible.

    Querying a private repo with the wrong gh account also yields 404 on
    /stacks, which previously got misread as 'stacked PRs not enabled'.
    """
    if repo_status == 404:
        return "no-access"
    if stacks_status == 404:
        return "disabled"
    return "enabled"


def api_status(ctx: Ctx, path: str) -> int:
    result = run(["gh", "api", "--include", "--silent", path], ctx, check=False)
    first = (result.stdout or result.stderr).splitlines()[:1]
    if first and first[0].startswith("HTTP/"):
        return int(first[0].split()[1])
    if "404" in result.stderr:
        return 404
    if result.returncode != 0:
        raise Fail(EXIT_API, f"gh api {path} failed: {result.stderr.strip()}")
    return 200


def make_ctx(remote: str) -> Ctx:
    url = run(["git", "remote", "get-url", remote], check=False).stdout.strip()
    if not url:
        raise Fail(EXIT_USAGE, f"not in a git repository with remote '{remote}'")
    env = os.environ.copy()
    env.setdefault("GH_STACK_NO_UPDATE_NOTIFIER", "1")
    gh_user = "$GH_TOKEN (caller-provided)"
    if not env.get("GH_TOKEN"):
        gh_user, _reason = preferred_gh_user_for_remote(url)
        token = gh_token_for_user(gh_user)
        if not token:
            raise Fail(
                EXIT_NO_ACCESS,
                f"no gh token for {gh_user}; run `gh auth login` for that account",
            )
        env["GH_TOKEN"] = token
    ctx = Ctx(remote=remote, env=env, gh_user=gh_user, repo=repo_from_remote_url(url))
    # Probe access before any GraphQL call so a wrong account reports exit 9, not a raw API error.
    ctx.stacks_api = classify_stacks_api(
        api_status(ctx, f"repos/{ctx.repo}"),
        api_status(ctx, f"repos/{ctx.repo}/stacks?per_page=1"),
    )
    if ctx.stacks_api == "no-access":
        raise Fail(EXIT_NO_ACCESS, f"{ctx.repo} is not visible to gh account {gh_user}")
    ctx.trunk = str(
        gh_json(ctx, "api", f"repos/{ctx.repo}", "--jq", ".default_branch | tojson")
    )
    ctx.worktrees = parse_worktrees(git("worktree", "list", "--porcelain"))
    return ctx


def repo_from_remote_url(url: str) -> str:
    """owner/name from ssh-alias, scp-style, or https remotes."""
    path = url.rstrip("/").removesuffix(".git")
    path = (
        path.split(":", 1)[1]
        if "://" not in path and ":" in path
        else path.split("://", 1)[-1].split("/", 1)[-1]
    )
    parts = path.strip("/").split("/")
    if len(parts) != 2 or not all(parts):
        raise Fail(EXIT_USAGE, f"cannot parse owner/repo from remote url {url!r}")
    return "/".join(parts)


def parse_worktrees(porcelain: str) -> dict[str, Path]:
    owners: dict[str, Path] = {}
    path: Optional[Path] = None
    for line in porcelain.splitlines():
        if line.startswith("worktree "):
            path = Path(line.removeprefix("worktree "))
        elif line.startswith("branch refs/heads/") and path:
            owners[line.removeprefix("branch refs/heads/")] = path
    return owners


# ------------------------------------------------------------------- state

PR_FIELDS = "number,headRefName,baseRefName,headRefOid,isDraft"


def to_pr(raw: dict[str, object], stack_number: Optional[int] = None) -> PullRequest:
    return PullRequest(
        number=int(str(raw["number"])),
        head=str(raw["headRefName"]),
        base=str(raw["baseRefName"]),
        head_sha=str(raw["headRefOid"]),
        is_draft=bool(raw["isDraft"]),
        stack_number=stack_number,
    )


def open_pr_for(ctx: Ctx, branch: str) -> Optional[PullRequest]:
    raw = gh_json(
        ctx, "pr", "list", "--state", "open", "--head", branch, "--json", PR_FIELDS
    )
    if not isinstance(raw, list) or not raw:
        return None
    stack = gh_json(
        ctx,
        "api",
        f"repos/{ctx.repo}/pulls/{raw[0]['number']}",
        "--jq",
        ".stack.number // 0",
    )
    return to_pr(raw[0], int(stack) if isinstance(stack, int) and stack > 0 else None)


def dependents_of(ctx: Ctx, branch: str) -> list[PullRequest]:
    raw = gh_json(
        ctx, "pr", "list", "--state", "open", "--base", branch, "--json", PR_FIELDS
    )
    return [to_pr(r) for r in raw] if isinstance(raw, list) else []


def infer_chain(ctx: Ctx, branch: str) -> list[Layer]:
    """Walk open-PR base/head links down to trunk and up through dependents."""
    if not branch:
        raise Fail(EXIT_USAGE, "detached HEAD; pass the branch to inspect")
    if branch == ctx.trunk:
        raise Fail(EXIT_USAGE, f"{branch} is the trunk; pass a PR branch")
    pr = open_pr_for(ctx, branch)
    if pr is None:
        return [Layer(branch, None)]
    chain = [Layer(branch, pr)]
    while chain[0].pr and chain[0].pr.base != ctx.trunk:
        below = open_pr_for(ctx, chain[0].pr.base)
        if below is None:
            raise Fail(
                EXIT_GUARD,
                f"{chain[0].branch} targets {chain[0].pr.base}, which has no open PR and is not trunk",
            )
        chain.insert(0, Layer(below.head, below))
    while True:
        above = dependents_of(ctx, chain[-1].branch)
        if not above:
            return chain
        if len(above) > 1:
            names = ", ".join(f"#{p.number}" for p in above)
            raise Fail(
                EXIT_GUARD,
                f"{chain[-1].branch} has several dependents ({names}); pass the branch of the intended tip",
            )
        top = open_pr_for(ctx, above[0].head)
        chain.append(Layer(above[0].head, top))


def tracked_stack(ctx: Ctx) -> Optional[dict[str, object]]:
    result = run(["gh", "stack", "view", "--json"], ctx, check=False)
    if result.returncode != 0:
        return None
    data = json.loads(result.stdout)
    return data if isinstance(data, dict) else None


def tracked_layers(ctx: Ctx, stack: dict[str, object]) -> list[Layer]:
    branches = stack.get("branches")
    if not isinstance(branches, list):
        return []
    return [
        Layer(str(b["name"]), open_pr_for(ctx, str(b["name"])))
        for b in branches
        if not b.get("isMerged")
    ]


def current_branch() -> str:
    return git("branch", "--show-current")


# ------------------------------------------------------------------ guards


def expected_bases(layers: list[Layer], trunk: str) -> dict[str, str]:
    return {
        layer.branch: (trunk if i == 0 else layers[i - 1].branch)
        for i, layer in enumerate(layers)
    }


def verify_layers(
    ctx: Ctx, layers: list[Layer], local_sha: dict[str, str], linked_required: bool
) -> list[str]:
    problems: list[str] = []
    bases = expected_bases(layers, ctx.trunk)
    stack_numbers = {layer.pr.stack_number for layer in layers if layer.pr}
    for layer in layers:
        pr = layer.pr
        if pr is None:
            problems.append(f"{layer.branch}: no open PR")
            continue
        if pr.base != bases[layer.branch]:
            problems.append(
                f"#{pr.number} {layer.branch}: base is {pr.base}, expected {bases[layer.branch]}"
            )
        if local_sha.get(layer.branch) and pr.head_sha != local_sha[layer.branch]:
            problems.append(
                f"#{pr.number} {layer.branch}: PR head {pr.head_sha[:9]} != local {local_sha[layer.branch][:9]}"
            )
    if (
        linked_required
        and len(layers) > 1
        and (None in stack_numbers or len(stack_numbers) != 1)
    ):
        problems.append(
            f"PRs are not linked into one GitHub stack (stack numbers: {sorted(map(str, stack_numbers))})"
        )
    return problems


def foreign_losses(unmatched: dict[str, list[str]], me: str) -> dict[str, list[str]]:
    """Per branch, authors (other than me) of remote commits the push would drop."""
    lost = {
        branch: sorted({e for e in emails if e != me})
        for branch, emails in unmatched.items()
    }
    return {branch: emails for branch, emails in lost.items() if emails}


def guard_foreign(ctx: Ctx, layers: list[Layer]) -> None:
    """Refuse to force-push over someone else's commits that local history lacks.

    The lease alone cannot catch this: we fetch first, so the lease compares
    against the fresh remote tip. `git cherry` matches by patch-id, so commits
    already rebased into the local layer do not count as lost.
    """
    me = git("config", "user.email")
    unmatched: dict[str, list[str]] = {}
    for layer in layers:
        remote_ref = f"refs/remotes/{ctx.remote}/{layer.branch}"
        if (
            run(
                ["git", "rev-parse", "-q", "--verify", remote_ref], check=False
            ).returncode
            != 0
        ):
            continue
        cherry = git(
            "cherry",
            f"refs/heads/{layer.branch}",
            remote_ref,
            f"{ctx.remote}/{ctx.trunk}",
        )
        missing = [
            line.split()[1] for line in cherry.splitlines() if line.startswith("+ ")
        ]
        unmatched[layer.branch] = [
            git("log", "-1", "--format=%ae", sha) for sha in missing
        ]
    lost = foreign_losses(unmatched, me)
    if lost:
        detail = "; ".join(f"{b}: {', '.join(e)}" for b, e in lost.items())
        raise Fail(
            EXIT_GUARD,
            f"push would drop other authors' remote commits ({detail}); rebase onto them, or pass --drop-foreign if they agreed",
        )


def guard_clean_owners(ctx: Ctx, branches: list[str]) -> None:
    for branch in branches:
        owner = ctx.worktrees.get(branch)
        if not owner:
            continue
        gitdir = Path(git("rev-parse", "--absolute-git-dir", cwd=owner))
        busy = [
            m
            for m in ("rebase-merge", "rebase-apply", "MERGE_HEAD", "CHERRY_PICK_HEAD")
            if (gitdir / m).exists()
        ]
        if busy:
            raise Fail(
                EXIT_GUARD,
                f"{owner} ({branch}) has an in-progress {busy[0]}; finish or abort it first",
            )
        if git("status", "--porcelain", "--untracked-files=no", cwd=owner):
            raise Fail(EXIT_GUARD, f"{owner} ({branch}) has uncommitted changes")


def ensure_local_matches_remote(ctx: Ctx, branch: str) -> None:
    remote_ref = f"{ctx.remote}/{branch}"
    local = run(
        ["git", "rev-parse", "-q", "--verify", f"refs/heads/{branch}"], check=False
    ).stdout.strip()
    remote = git("rev-parse", remote_ref)
    if not local:
        # gh stack init would otherwise create the branch from the layer below.
        git("branch", "--track", branch, remote_ref)
    elif (
        local != remote
        and run(
            ["git", "merge-base", "--is-ancestor", local, remote], check=False
        ).returncode
        == 0
    ):
        if branch in ctx.worktrees:
            git("merge", "--ff-only", remote_ref, cwd=ctx.worktrees[branch])
        else:
            git("branch", "-f", branch, remote_ref)
    elif local != remote:
        raise Fail(
            EXIT_GUARD,
            f"local {branch} has diverged from {remote_ref}; reconcile before adopting",
        )


# ---------------------------------------------------------------- commands


def require_tracked(ctx: Ctx) -> list[Layer]:
    stack = tracked_stack(ctx)
    if stack is None:
        raise Fail(
            EXIT_USAGE,
            "current branch is not in a gh stack; run `pr_stack.py adopt` first",
        )
    return tracked_layers(ctx, stack)


def local_shas(layers: list[Layer]) -> dict[str, str]:
    return {
        layer.branch: git("rev-parse", f"refs/heads/{layer.branch}") for layer in layers
    }


def cmd_detect(ctx: Ctx, args: argparse.Namespace) -> int:
    branch = args.branch or current_branch()
    stack = tracked_stack(ctx) if not args.branch else None
    layers = tracked_layers(ctx, stack) if stack else infer_chain(ctx, branch)
    report = {
        "repo": ctx.repo,
        "ghUser": ctx.gh_user,
        "stacksApi": ctx.stacks_api,
        "trunk": ctx.trunk,
        "branch": branch,
        "tracked": stack is not None,
        "mode": "stacked" if len(layers) > 1 else "standalone",
        "linkedStack": sorted(
            {
                layer.pr.stack_number
                for layer in layers
                if layer.pr and layer.pr.stack_number
            }
        ),
        "layers": [
            {
                "branch": layer.branch,
                "pr": layer.pr.number if layer.pr else None,
                "base": layer.pr.base if layer.pr else None,
                "draft": layer.pr.is_draft if layer.pr else None,
                "worktree": str(ctx.worktrees[layer.branch])
                if layer.branch in ctx.worktrees
                else None,
            }
            for layer in layers
        ],
    }
    print(json.dumps(report, indent=2))
    return EXIT_OK


def cmd_adopt(ctx: Ctx, args: argparse.Namespace) -> int:
    start = current_branch()
    if tracked_stack(ctx) is not None:
        print("already tracked by gh stack", file=sys.stderr)
        layers = require_tracked(ctx)
    else:
        layers = infer_chain(ctx, args.branch or start)
        if len(layers) < 2:
            raise Fail(
                EXIT_USAGE, f"{layers[0].branch} has no stacked PRs above or below it"
            )
        git("fetch", ctx.remote, *[layer.branch for layer in layers], ctx.trunk)
        for layer in layers:
            ensure_local_matches_remote(ctx, layer.branch)
        guard_clean_owners(ctx, [start])
        code = gh_stack(
            ctx, "init", "--base", ctx.trunk, *[layer.branch for layer in layers]
        )
        if code != 0:
            return code
        # init checks out the top layer here when no other worktree owns it;
        # adopting is bookkeeping, so leave this worktree on the branch it started on.
        if start and current_branch() != start:
            git("switch", start)
    if ctx.stacks_api == "enabled" and not args.no_link:
        numbers = [str(layer.pr.number) for layer in layers if layer.pr]
        linked = {layer.pr.stack_number for layer in layers if layer.pr}
        if len(numbers) > 1 and (None in linked or len(linked) != 1):
            # PR numbers (not branch names) so link never pushes local refs.
            code = gh_stack(
                ctx, "link", "--base", ctx.trunk, "--remote", ctx.remote, *numbers
            )
            if code != 0:
                return code
    return EXIT_OK


def cmd_restack(ctx: Ctx, args: argparse.Namespace) -> int:
    if args.cont or args.abort:
        code = gh_stack(ctx, "rebase", "--continue" if args.cont else "--abort")
    else:
        layers = require_tracked(ctx)
        guard_clean_owners(ctx, [layer.branch for layer in layers])
        flags = ["--no-trunk"] if args.no_trunk else ["--remote", ctx.remote]
        code = gh_stack(ctx, "rebase", *flags)
    return EXIT_CONFLICT if code == GH_STACK_CONFLICT else code


def cmd_amend(ctx: Ctx, args: argparse.Namespace) -> int:
    """Fold staged changes into a lower layer, then cascade upward.

    `git rebase --update-refs` skips branches checked out in other worktrees,
    so the fixup is squashed inside the layer's owning worktree instead.
    """
    stack = tracked_stack(ctx)
    if stack is None:
        raise Fail(EXIT_USAGE, "not in a gh stack; run `pr_stack.py adopt` first")
    branches = stack.get("branches")
    entry = (
        next(
            (
                b
                for b in branches
                if isinstance(b, dict) and b.get("name") == args.branch
            ),
            None,
        )
        if isinstance(branches, list)
        else None
    )
    if entry is None:
        raise Fail(EXIT_USAGE, f"{args.branch} is not a layer of the current stack")
    owner = ctx.worktrees.get(args.branch)
    if (
        owner is None
        or owner.resolve() != Path(git("rev-parse", "--show-toplevel")).resolve()
    ):
        raise Fail(
            EXIT_GUARD,
            f"run amend from the worktree that has {args.branch} checked out ({owner or 'none: check it out first'})",
        )
    if not git("diff", "--cached", "--name-only"):
        raise Fail(EXIT_USAGE, "nothing staged to amend")
    git("commit", "--quiet", f"--fixup={args.target or 'HEAD'}")
    # Non-interactive autosquash: accept the generated todo list as-is, never open an editor.
    rebase_env = {**ctx.env, "GIT_SEQUENCE_EDITOR": ":", "GIT_EDITOR": "true"}
    squash = subprocess.run(
        [
            "git",
            "rebase",
            "--quiet",
            "--interactive",
            "--autosquash",
            str(entry["base"]),
        ],
        env=rebase_env,
        stdin=subprocess.DEVNULL,
    )
    if squash.returncode != 0:
        print(
            "autosquash stopped; resolve, `git rebase --continue`, then `pr_stack.py restack --no-trunk`",
            file=sys.stderr,
        )
        return EXIT_CONFLICT
    code = gh_stack(ctx, "rebase", "--upstack", "--no-trunk")
    return EXIT_CONFLICT if code == GH_STACK_CONFLICT else code


def cmd_push(ctx: Ctx, args: argparse.Namespace) -> int:
    layers = require_tracked(ctx)
    git("fetch", ctx.remote)
    if not args.drop_foreign:
        guard_foreign(ctx, layers)
    if ctx.stacks_api == "enabled":
        # submit pushes atomically, opens draft PRs for new layers, and links the stack.
        code = gh_stack(ctx, "submit", "--auto", "--remote", ctx.remote)
    else:
        # Retarget before pushing: GitHub requests code owners for every file in a
        # PR's diff, so a rebased head briefly compared against its old base pulls
        # in owners of all trunk commits since that base.
        retarget_prs(ctx, layers, only_pushed_bases=True)
        code = gh_stack(ctx, "push", "--remote", ctx.remote)
        if code == 0:
            # Bases that are new layers exist on the remote only after the push.
            retarget_prs(ctx, layers)
            open_missing_prs(ctx, layers)
    if code != 0:
        return code
    return cmd_verify(ctx, args)


def retarget_prs(
    ctx: Ctx, layers: list[Layer], only_pushed_bases: bool = False
) -> None:
    for branch, base in expected_bases(layers, ctx.trunk).items():
        pr = open_pr_for(ctx, branch)
        if pr is None or pr.base == base:
            continue
        if only_pushed_bases and not remote_branch_exists(ctx, base):
            continue
        run(["gh", "pr", "edit", str(pr.number), "--base", base], ctx)


def remote_branch_exists(ctx: Ctx, branch: str) -> bool:
    ref = f"refs/remotes/{ctx.remote}/{branch}"
    return run(["git", "rev-parse", "-q", "--verify", ref], check=False).returncode == 0


def open_missing_prs(ctx: Ctx, layers: list[Layer]) -> None:
    for branch, base in expected_bases(layers, ctx.trunk).items():
        if open_pr_for(ctx, branch) is None:
            run(
                [
                    "gh",
                    "pr",
                    "create",
                    "--draft",
                    "--fill",
                    "--head",
                    branch,
                    "--base",
                    base,
                ],
                ctx,
            )


def cmd_verify(ctx: Ctx, _args: argparse.Namespace) -> int:
    layers = require_tracked(ctx)
    problems = verify_layers(
        ctx, layers, local_shas(layers), linked_required=ctx.stacks_api == "enabled"
    )
    for layer in layers:
        pr = layer.pr
        print(
            f"  #{pr.number if pr else '-'}  {layer.branch}  <- {pr.base if pr else '?'}{'  (draft)' if pr and pr.is_draft else ''}"
        )
    for problem in problems:
        print(f"MISMATCH: {problem}")
    print(
        f"RESULT: {'mismatch' if problems else 'ok'} ({len(layers)} layers, stacks api {ctx.stacks_api})"
    )
    return EXIT_MISMATCH if problems else EXIT_OK


def cmd_land(ctx: Ctx, args: argparse.Namespace) -> int:
    layers = require_tracked(ctx)
    numbers = [layer.pr.number for layer in layers if layer.pr]
    if args.pr not in numbers:
        raise Fail(
            EXIT_USAGE, f"#{args.pr} is not an open PR in this stack ({numbers})"
        )
    to_merge = layers[: numbers.index(args.pr) + 1]
    drafts = [
        f"#{layer.pr.number}" for layer in to_merge if layer.pr and layer.pr.is_draft
    ]
    if drafts:
        raise Fail(
            EXIT_GUARD,
            f"draft PRs would be merged: {', '.join(drafts)}; mark them ready first",
        )
    if ctx.stacks_api == "enabled":
        code = gh_stack(ctx, "merge", str(args.pr), "--yes", f"--{args.method}")
    elif len(to_merge) == 1:
        # Never --auto and never --delete-branch: dependents still target it.
        code = run(
            ["gh", "pr", "merge", str(args.pr), f"--{args.method}"], ctx, check=False
        ).returncode
    else:
        raise Fail(EXIT_GUARD, "stacks API disabled: land one bottom PR at a time")
    if code != 0:
        return code
    code = gh_stack(ctx, "sync", "--remote", ctx.remote)
    return EXIT_CONFLICT if code == GH_STACK_CONFLICT else code


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--remote", default="origin")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser(
        "detect", help="print stack/auth/stacks-API determination as JSON"
    )
    p.add_argument("branch", nargs="?")
    p = sub.add_parser(
        "adopt", help="track an existing PR chain with gh stack and link it on GitHub"
    )
    p.add_argument("branch", nargs="?")
    p.add_argument("--no-link", action="store_true")
    p = sub.add_parser("restack", help="cascade-rebase the stack across its worktrees")
    p.add_argument("--no-trunk", action="store_true")
    p.add_argument("--continue", dest="cont", action="store_true")
    p.add_argument("--abort", action="store_true")
    p = sub.add_parser(
        "amend", help="fold staged changes into a layer, then restack above it"
    )
    p.add_argument("branch")
    p.add_argument("--target", help="commit to fix up (default: the layer's tip)")
    p = sub.add_parser("push", help="guarded push + PR/stack sync, then verify")
    p.add_argument("--drop-foreign", action="store_true")
    sub.add_parser("verify", help="check PR bases, heads, and stack linkage")
    p = sub.add_parser("land", help="merge layers up to PR, then sync the rest")
    p.add_argument("pr", type=int)
    p.add_argument("--method", choices=["squash", "merge", "rebase"], required=True)
    args = parser.parse_args()

    handlers = {
        "detect": cmd_detect,
        "adopt": cmd_adopt,
        "restack": cmd_restack,
        "amend": cmd_amend,
        "push": cmd_push,
        "verify": cmd_verify,
        "land": cmd_land,
    }
    try:
        return handlers[args.command](make_ctx(args.remote), args)
    except Fail as failure:
        print(f"ERROR: {failure}", file=sys.stderr)
        return failure.code


if __name__ == "__main__":
    sys.exit(main())
