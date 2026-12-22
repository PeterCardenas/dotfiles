#!/usr/bin/env python3
"""Hand work to an agentic.nvim session in Herdr, or find an earlier session to continue."""
import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

SESSIONS = Path.home() / ".cache/nvim/agentic/sessions"
PI_SESSIONS = Path.home() / ".pi/agent/sessions"

# Submitting through the plugin leaves any draft in the prompt buffer alone, unlike typing into the pane.
SUBMIT_LUA = """(function(path)
  local ok, registry = pcall(require, 'agentic.session_registry')
  if not ok then return 'wait: agentic.nvim is not loaded' end
  local session = registry.sessions[vim.api.nvim_get_current_tabpage()]
  if not session then
    local all = vim.tbl_values(registry.sessions)
    if #all > 1 then return 'error: several agentic sessions in this Neovim; focus the intended tab' end
    session = all[1]
  end
  if not session or not session.session_id then return 'wait: no ready agentic session' end
  session:_handle_input_submit(table.concat(vim.fn.readfile(path), '\\n'))
  return 'ok: ' .. session.session_id
end)(_A)"""


class HandoffError(Exception):
    pass


def run(*command, check=True, **kwargs):
    result = subprocess.run(command, text=True, capture_output=True, **kwargs)
    if check and result.returncode:
        raise HandoffError(f"{' '.join(command[:4])} failed: {(result.stderr or result.stdout).strip()}")
    return result


def herdr(*args):
    return json.loads(run("herdr", *args).stdout)["result"]


def git(directory, *args, check=True):
    return run("git", "-C", str(directory), *args, check=check).stdout.strip()


def worktree_paths(directory):
    """Every checkout of the repository, main checkout first; empty outside Git."""
    lines = git(directory, "worktree", "list", "--porcelain", check=False).splitlines()
    return [line.removeprefix("worktree ") for line in lines if line.startswith("worktree ")]


def is_within(path, root):
    return Path(path) == Path(root) or Path(root) in Path(path).parents


# --- delivering a handoff -------------------------------------------------


def agent_panes(worktree):
    """agentic.nvim panes in a worktree, except the one this script runs from."""
    return [
        pane for pane in herdr("agent", "list")["agents"]
        if pane.get("agent") == "agentic.nvim"
        and is_within(pane["cwd"], worktree)
        and pane["pane_id"] != os.environ.get("HERDR_PANE_ID")
    ]


def nvim_socket(pane_id):
    """Neovim's UI process owns the pane, but its child process owns the RPC socket."""
    info = herdr("pane", "process-info", "--pane", pane_id)["process_info"]
    runtime = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")
    for process in info["foreground_processes"]:
        if process["name"] != "nvim":
            continue
        children = run("pgrep", "-P", str(process["pid"]), check=False).stdout.split()
        for pid in [str(process["pid"]), *children]:
            socket = runtime / f"nvim.{pid}.0"
            if socket.exists():
                return socket
    return None


def submit(pane_id, handoff, timeout):
    deadline = time.monotonic() + timeout
    status = "wait: Neovim has not started"
    while time.monotonic() < deadline:
        socket = nvim_socket(pane_id)
        if socket:
            path = str(handoff).replace("'", "''")
            expression = f"luaeval({json.dumps(SUBMIT_LUA)}, '{path}')"
            # Without --headless, Neovim mixes terminal queries into the output.
            result = run("nvim", "--headless", "--server", str(socket), "--remote-expr", expression,
                         check=False, timeout=30, stdin=subprocess.DEVNULL)
            status = (result.stdout or result.stderr).strip()
            if status.startswith("ok: "):
                return status.removeprefix("ok: ")
            # Only an explicit "not ready" is safe to retry: anything else may already have been submitted.
            if not status.startswith("wait: "):
                raise HandoffError(f"Unclear result from {pane_id}; check it before retrying: {status!r}")
        time.sleep(1)
    raise HandoffError(f"Not submitted to {pane_id}: {status}")


def confirm(session_id, handoff, timeout=30):
    """The saved user message is proof the session accepted the handoff."""
    expected = handoff.read_text().rstrip("\n")
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for path in SESSIONS.glob(f"*/{session_id}.jsonl"):
            if any(m["type"] == "user" and m.get("text", "").rstrip("\n") == expected for m in messages(path)):
                return path
        time.sleep(1)
    raise HandoffError(f"Submitted to {session_id}, but it was not recorded. Check the pane before retrying.")


def deliver(pane_id, handoff, timeout):
    session_id = submit(pane_id, handoff, timeout)
    transcript = confirm(session_id, handoff)
    print(json.dumps({"pane": pane_id, "session": session_id, "transcript": str(transcript)}, indent=2))


def fetch(checkout, branch):
    if run("git", "-C", str(checkout), "fetch", "origin", branch, check=False).returncode == 0:
        return
    # The forwarded SSH agent is often dead in long-lived panes; gh credentials still work.
    slug = re.search(r"[:/]([^/:]+/[^/]+?)(?:\.git)?$", git(checkout, "remote", "get-url", "origin"))
    if not slug:
        raise HandoffError("Cannot fetch origin, and its URL is not a GitHub repository.")
    git(
        checkout, "-c", "credential.https://github.com.helper=",
        "-c", "credential.https://github.com.helper=!fish -c 'gh auth git-credential $argv'",
        "fetch", f"https://github.com/{slug[1]}.git", f"+refs/heads/{branch}:refs/remotes/origin/{branch}",
    )


def worktree_for_branch(checkout, branch):
    path = None
    for line in git(checkout, "worktree", "list", "--porcelain").splitlines():
        if line.startswith("worktree "):
            path = line.removeprefix("worktree ")
        elif line == f"branch refs/heads/{branch}":
            return path
    return None


def create_worktree(repo, branch, base):
    common = Path(git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    group = next(
        (w for w in herdr("workspace", "list")["workspaces"]
         if (w.get("worktree") or {}).get("repo_key") == str(common) and not w["worktree"]["is_linked_worktree"]),
        None,
    )
    # Herdr only groups a repository once it has a linked worktree, so the first one resolves by path.
    checkout = group["worktree"]["checkout_path"] if group else worktree_paths(repo)[0]
    if not base:
        base = git(checkout, "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
        fetch(checkout, base.removeprefix("origin/"))
    else:
        base = git(repo, "rev-parse", "--verify", f"{base}^{{commit}}")
    stol = run("fish", "-c", "stol_project_dir $argv", checkout, check=False)
    if stol.returncode == 0:
        if not group:
            raise HandoffError(f"No Herdr workspace group for {common}; open the repository's base checkout first.")
        # Mentioning herdr_new_worktree autoloads the file that also defines the stol helper.
        run("fish", "-c", "functions -q herdr_new_worktree; herdr_stol_new_worktree $argv",
            group["workspace_id"], stol.stdout.strip(), branch, base, "--no-focus")
    else:
        name = branch.replace("/", "-")
        # Bare layouts keep worktrees beside .bare; a plain clone's worktree must not nest inside it.
        path = common.parent.with_name(f"{common.parent.name}-{name}") if common.name == ".git" else common.parent / name
        source = ["--workspace", group["workspace_id"]] if group else ["--cwd", checkout]
        run("herdr", "worktree", "create", *source, "--branch", branch, "--base", base, "--path", str(path), "--no-focus")
    created = worktree_for_branch(checkout, branch)
    if not created:
        raise HandoffError(f"No worktree has {branch} checked out after creation.")
    return created


def shell_pane(worktree):
    """A pane at a shell prompt in the worktree, without touching anything already running there."""
    def workspace():
        return next((w for w in herdr("workspace", "list")["workspaces"]
                     if (w.get("worktree") or {}).get("checkout_path") == str(worktree)), None)

    found = workspace()
    # A just-opened shell is still running its startup files, so give it time to reach the prompt.
    deadline = time.monotonic() + 15
    if not found:
        run("herdr", "worktree", "open", "--cwd", str(worktree), "--path", str(worktree), "--no-focus")
        found = workspace()
        if not found:
            raise HandoffError(f"Herdr did not open a workspace for {worktree}.")
    while time.monotonic() < deadline:
        panes = herdr("pane", "list", "--workspace", found["workspace_id"])["panes"]
        for pane in panes:
            info = herdr("pane", "process-info", "--pane", pane["pane_id"])["process_info"]
            if [p["pid"] for p in info["foreground_processes"]] == [info["shell_pid"]]:
                return pane["pane_id"]
        if len(panes) > 1 or panes[0].get("agent"):
            break  # An established workspace, not one that is still starting.
        time.sleep(0.5)
    tab = herdr("tab", "create", "--workspace", found["workspace_id"], "--cwd", str(worktree), "--no-focus")
    return tab["root_pane"]["pane_id"]


def launch(args):
    if args.worktree:
        worktree = git(args.worktree, "rev-parse", "--show-toplevel")
    else:
        worktree = worktree_for_branch(args.repo, args.branch) or create_worktree(args.repo, args.branch, args.base)
    busy = agent_panes(worktree)
    if busy:
        panes = ", ".join(f"{p['pane_id']} ({p['agent_status']})" for p in busy)
        raise HandoffError(f"{worktree} already has an agent: {panes}. Use send, or another branch.")
    pane_id = shell_pane(worktree)
    print(f"worktree: {worktree}", file=sys.stderr)
    run("herdr", "pane", "run", pane_id, "nvim -c AgenticFullscreen")
    deliver(pane_id, args.file, args.timeout)


def send(args):
    deliver(args.pane, args.file, args.timeout)


def list_agents(_args):
    for pane in herdr("agent", "list")["agents"]:
        if pane["pane_id"] != os.environ.get("HERDR_PANE_ID"):
            branch = git(pane["cwd"], "branch", "--show-current", check=False)
            print(pane["pane_id"], pane["agent"], pane["agent_status"], branch or "-", pane["cwd"], sep="\t")


# --- picking up earlier work ----------------------------------------------


def messages(path):
    with path.open(errors="replace") as lines:
        for line in lines:
            try:
                message = json.loads(line).get("message")
            except json.JSONDecodeError:
                continue  # A live session may be mid-write.
            if message:
                yield message


def find(args):
    current = os.environ.get("PI_SESSION_ID") or os.environ.get("CLAUDE_CODE_SESSION_ID")
    if not current:
        print("Current session unknown: it may be listed below.", file=sys.stderr)
    root = git(args.cwd, "rev-parse", "--show-toplevel", check=False) or str(Path(args.cwd).resolve())
    worktrees = worktree_paths(root) or [root]
    metas = []
    for path in SESSIONS.glob("[!_]*/*.meta.json"):
        try:
            meta = json.loads(path.read_text())
        except json.JSONDecodeError:
            continue
        if meta.get("starting_cwd") and current not in (meta.get("session_id"), meta.get("acp_session_id")):
            metas.append((path, meta))
    # Session folders are per repository, so they still cover worktrees that were since removed.
    folders = {p.parent for p, m in metas if any(is_within(m["starting_cwd"], w) for w in worktrees)}
    words = [word.lower() for word in args.query]
    rows = []
    for path, meta in metas:
        here = is_within(meta["starting_cwd"], root)
        transcript = path.with_name(path.name.replace(".meta.json", ".jsonl"))
        if not transcript.exists() or not (args.all or here or path.parent in folders):
            continue
        rows.append((here, meta.get("updated_at") or 0, meta, transcript))
    rows.sort(key=lambda row: row[:2], reverse=True)
    shown = 0
    for here, updated, meta, transcript in rows:
        prompts = [m.get("text", "") for m in messages(transcript) if m["type"] == "user"]
        text = " ".join([meta.get("title") or "", *prompts]).lower()
        if not prompts or not all(word in text for word in words):
            continue
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(updated))
        print(f"{when}  {'this worktree' if here else 'elsewhere'}  {meta['session_id']}")
        print(f"  title: {' '.join((meta.get('title') or '').split())[:120]}\n  cwd:   {meta['starting_cwd']}")
        print(f"  last prompt: {' '.join(prompts[-1].split())[:200]}")
        shown += 1
        if shown == args.limit:
            break
    if not shown:
        raise HandoffError("No matching session. Try fewer words or --all.")


def show(args):
    transcript = next(SESSIONS.glob(f"[!_]*/{args.session}.jsonl"), None)
    if not transcript:
        raise HandoffError(f"No transcript for {args.session}.")
    turns = []
    after_tool = False
    for message in messages(transcript):
        if message["type"] == "user":
            turns.append([message.get("text", ""), ""])
        elif message["type"] == "tool_call":
            after_tool = True
        elif message["type"] == "agent" and turns:
            # Text after the last tool call is the turn's answer; earlier text is progress narration.
            turns[-1][1] = ("" if after_tool else turns[-1][1]) + message.get("text", "")
            after_tool = False
    print(f"transcript: {transcript}")
    for path in PI_SESSIONS.glob(f"*/*_{args.session}.jsonl"):
        print(f"pi session: {path}\nsubagent artifacts, if any: {path.parent / 'subagent-artifacts'}")
    for number, (prompt, answer) in enumerate(turns, 1):
        recent = number > len(turns) - args.turns
        print(f"\n## Prompt {number}\n{prompt if recent else prompt[:600]}")
        if recent:
            print(f"\n## Answer {number}\n{answer.strip() or '(no final answer: interrupted or still running)'}")


def handoff_file(value):
    path = Path(value).resolve()
    if not path.is_file() or not path.read_text().strip():
        raise argparse.ArgumentTypeError(f"{value} is missing or empty")
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True)

    command = commands.add_parser("launch", help="start a new agent in a worktree and submit the handoff")
    target = command.add_mutually_exclusive_group(required=True)
    target.add_argument("--branch", help="branch to check out, created if needed")
    target.add_argument("--worktree", help="existing worktree")
    command.add_argument("--repo", default=".", help="any checkout of the target repository (default: cwd)")
    command.add_argument("--base", help="start point for a new branch (default: latest origin default branch)")
    command.add_argument("--file", type=handoff_file, required=True)
    command.add_argument("--timeout", type=int, default=90)
    command.set_defaults(action=launch)

    command = commands.add_parser("send", help="submit the handoff to a running agentic.nvim pane")
    command.add_argument("--pane", required=True)
    command.add_argument("--file", type=handoff_file, required=True)
    command.add_argument("--timeout", type=int, default=20)
    command.set_defaults(action=send)

    commands.add_parser("agents", help="list running agents").set_defaults(action=list_agents)

    command = commands.add_parser("find", help="list earlier sessions, this worktree first")
    command.add_argument("query", nargs="*", help="words that must all appear in the title or prompts")
    command.add_argument("--cwd", default=".")
    command.add_argument("--all", action="store_true", help="search every repository")
    command.add_argument("--limit", type=int, default=5)
    command.set_defaults(action=find)

    command = commands.add_parser("show", help="print a session's prompts and latest answers")
    command.add_argument("session")
    command.add_argument("--turns", type=int, default=3, help="recent turns to print in full")
    command.set_defaults(action=show)

    args = parser.parse_args()
    try:
        args.action(args)
    except (HandoffError, subprocess.TimeoutExpired) as error:
        sys.exit(f"handoff: {error}")


if __name__ == "__main__":
    main()
