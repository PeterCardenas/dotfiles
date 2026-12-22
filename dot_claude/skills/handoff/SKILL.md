---
name: handoff
description: Pass work between agent sessions, in either direction. Use when the user wants a different agent, session, worktree, or Herdr workspace to do some work ("hand this off", "give handoff", "have another agent do it", "do this in a new worktree/workspace", "tell the other session", "start fresh with this context"), or wants this session to resume earlier work ("continue from the previous session", "pick up where the last agent left off", "there was a previous session that..."). Infer it from intent; the word "handoff" is not required. Not for subagents inside this session, or for just creating an empty worktree.
---

# Handoff

`script=~/.claude/skills/handoff/scripts/handoff.py` does the mechanics. Don't rebuild them from Herdr or Neovim config.

A handoff request authorizes using the user's live Herdr session for that handoff.

## Give work away

Pick the destination from what the user said and the work itself:

| Destination | When | Command |
|---|---|---|
| New agent | new worktree/workspace, a separate PR, or another repo | `$script launch --branch NAME [--repo DIR] [--base REF] --file F` |
| New agent, existing worktree | fresh context for the same work | `$script launch --worktree DIR --file F` |
| Running agent | "the other session", or an agent already owns that branch/PR | `$script agents`, then `$script send --pane ID --file F` |
| Text only | the user wants to paste it, or it is for a person | print it in a fenced block |

If the user just says "give handoff", use a running agent that clearly owns the work; otherwise print text. Ask only when several destinations fit equally well.

1. Write the handoff to a temporary file. The script submits its full text as the prompt.
2. Run the command. A new branch starts from the latest default branch: pass `--base` to stack on current work. Uncommitted changes don't travel to a new worktree, so commit them or say where they are.
3. **Stop working on what you handed off.** The new agent owns it, including the edits. Do any remaining part the user gave you, then report the pane, worktree, and what the agent will do. Don't wait for it unless asked.

If the script fails, report it. Don't do the work here instead, and don't resend until you've checked the pane: it may have arrived.

### What to write

The reader has none of this conversation. Include what applies, briefly:

- **Goal** and why, quoting the user where wording matters
- **Where:** repo, worktree, branch, PR
- **State:** done, in progress, uncommitted
- **Decisions** already made, and approaches that failed
- **Evidence:** paths, commands, errors. Mark what you haven't verified.
- **Done when:** how to verify, and how far to go
- This session's ID (`$PI_SESSION_ID`), for `$script show`

Don't include secrets. Don't invent constraints: a limit the user didn't set is yours, so leave it out or label it a suggestion.

### How far the agent should go

Decide it yourself and state it in the handoff; don't ask the user.

- If the user said (push, open a PR, don't push), pass that on exactly.
- Otherwise carry over how this work has been going. Push when that is the natural finish: it's for a PR, the branch already has one, or the user has been having changes pushed.
- Stop at local commits or a report when the work is exploratory, or the user is still choosing an approach.
- Merging, deploying, publishing, and messaging other people need the user's explicit say-so. Pass on that permission only if they gave it.

## Pick work up

1. If the user pasted a handoff, use it. Otherwise run `$script find [WORDS]`. It lists this worktree's sessions first and leaves out the current one.
2. Match on what the user described, then branch and recency. The newest session isn't always the right one. Ask only if two still fit.
3. Run `$script show ID` (`--turns N` for more). Open the Pi session or subagent artifacts it lists only when the answers leave a gap, or the user asks for depth.
4. Check `git status`, the log, and any PR. Trust those over the transcript, which may be stale.
5. Say in one line which session you're continuing and what's left, then keep going. The rules above also decide whether to push.

If that session is still working in the same worktree (`$script agents`), tell the user before editing.
