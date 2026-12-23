---
name: pr-branch-ops
description: "MUST use for repository-specific questions about whether multiple GitHub PRs need to be stacked, and whenever a task involves a PR stack or a PR that may have dependents—including CI or generated-artifact repair, rebasing, amending, force-pushing, splitting, retargeting, deleting, merging, or CODEOWNERS recovery. Runs one script on top of `gh stack` that detects the stack and gh account, restacks across worktrees, guards pushes, and verifies each PR. Do not use for local-only Git work, conceptual questions about stacks, or confirmed standalone PR work."
---

# PR Branch Operations

All mechanics go through one script; do not hand-roll `git rebase --update-refs`, per-branch `git push`, or `gh pr list --base` loops.

```bash
S=~/.claude/skills/pr-branch-ops/scripts/pr_stack.py
$S detect [branch]                 # JSON: repo, gh account, stacksApi, mode, layers + owning worktrees
$S adopt [branch]                  # track an existing PR chain with gh stack and link it on GitHub
$S restack [--no-trunk]            # cascade rebase across worktrees; --continue / --abort after conflicts
$S amend <layer-branch>            # fold STAGED changes into that layer, then restack above it
$S push [--drop-foreign]           # guarded push + PR/stack sync, then verify
$S verify                          # PR bases, heads == local, single linked stack
$S land <pr> --method squash       # merge layers up to <pr> (explicit request only), then sync the rest
```

The script picks the gh account from the remote (same mapping as the gh hook) and decides itself whether stacked PRs are available, so never conclude "stacks are disabled" from a bare `gh api` 404: that is usually the wrong account.

| Exit | Meaning | Next action |
|---|---|---|
| 0 | ok | Continue |
| 2 | usage / not tracked / detached | `detect`, then `adopt` or pass the branch |
| 3 | rebase conflict | Resolve in the reported worktree by intent of both sides, `git add`, `restack --continue` (ask if intents conflict) |
| 4 | gh/API error | Fix auth/args; do not fall back to manual git |
| 5 | guard refused | Read the message; dirty/busy worktree → stop and ask; foreign commits → rebase onto them, or ask before `--drop-foreign` |
| 6 | verify mismatch | Fix the listed PR (base/head/link) and rerun `verify` |
| 9 | repo invisible to resolved gh account | Report; do not retry with another account |
| other | raw `gh stack` code ([reference](https://github.com/github/gh-stack/blob/v0.3.0/docs/src/content/docs/reference/cli.md#exit-codes)) | Report |

## Workflow

1. `detect` first. `mode: standalone` → ordinary rebase / `--force-with-lease` push / `gh pr view` verification. `mode: stacked` and `tracked: false` → `adopt`.
2. Edit in the worktree that owns the layer (`layers[].worktree`). Never switch another worktree's branch or start new worktrees unless asked.
3. Commit new work on its layer; use `amend <layer>` to fold a fix into an earlier layer.
4. `restack`, run the relevant tests per affected layer, then `push`.
5. After pushing, wait with the `github-ci-wait` skill per PR, bottom-up.

## Judgment the script cannot make

- **CI / generated artifacts:** repair bottom-up. Reproduce at each layer, commit only that layer's delta, prove it passes, then `restack`. Never regenerate once at the tip and redistribute.
- **Merging:** only when explicitly asked; never enable auto-merge unless asked. `land` refuses drafts; confirm approval, green required checks, and resolved blocking threads first.
- **Splitting/reordering:** `gh stack modify` is TUI-only. Build new branches from the right base, then `gh stack unstack --local` and `adopt` the new chain.
- **CODEOWNERS after a rewrite:** run `verify` before concluding history is wrong; check CODEOWNERS for the current paths and review-request events; remove only requests caused by a transient bad diff; re-query and report the final reviewer set.
- **Closed/deleted layers:** never temporarily push an old SHA to a branch that open PRs target; retarget dependents first.
- **Base changes:** retarget a PR before pushing the rebase that moves it. A head pushed against its old base puts every trunk commit since that base in the diff, and GitHub requests all of their code owners. `push` already retargets first; keep that order for anything done outside it.

## Final report

Standalone vs stacked (from `detect`), layers rebased/pushed/merged, the final `verify` RESULT line, tests run, CI state, and reviewer changes.
