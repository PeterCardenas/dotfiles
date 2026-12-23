# Herdr 0.9.1 configuration contract

Herdr 0.9.1 is installed from `~/.local/bin/herdr`; the canonical config is
installed at `~/.config/herdr/config.toml`. `HERDR_CONFIG_PATH` is supported.
Validation is isolated with both `HOME`/`XDG_CONFIG_HOME` and the override.

## Active configuration

Herdr's prefix is **Ctrl-B** (`ctrl+b`), matching tmux. The explicit keymap
also mirrors tmux where Herdr has an equivalent: `prefix+c/,/p/n/1..9/&/[` for
tabs and copy mode, `prefix+h/j/k/l` plus arrows for pane focus,
`prefix+o/;/%/\"/x/r` for pane cycling, last-pane, splitting, closing, and
resizing, both `prefix+z` and `prefix+ctrl+z` for zooming, `prefix+d` to detach,
with `prefix+w` for workspace navigation and `ctrl+f` for a compact 65% × 60%
searchable workspace popup sorted by most recent access. Herdr-only actions
remain on non-tmux chords.

The desktop tab bar has one mandatory status command:
`~/.config/tmux/scripts/status_metrics.sh --format herdr --short`. The collector
first produces a versioned colored-run protocol (`--format protocol`), then
renders that same model as tmux styles, GNOME-terminal ANSI, or Herdr text.
Herdr 0.9.1 deliberately strips terminal control sequences from command status
output and exposes no per-command-run color field, so its text, icons, ordering,
and spacing match while per-run colors cannot. The `tokyo-night` Herdr theme
keeps the surrounding bar palette aligned with tmux. Herdr runs the command
every 10 seconds with a 25-second command timeout; this contract test also
enforces a 30-second test timeout and nonempty plain output. Entries are
separated by ` | `.

`agentic.nvim` reports its aggregate prompted-session lifecycle directly from
Neovim to the enclosing `HERDR_PANE_ID` as `working` or `idle`, and releases the
authority on suspend/exit. After each response, it independently generates a
workspace label from the full conversation's completed work and renames the
enclosing `HERDR_WORKSPACE_ID` only when Herdr's workspace list marks it as a
linked worktree with an open base workspace in the same repository group.
An open checkout alone does not establish sidebar group membership.
The label is limited to 20 Unicode characters and does not replace Agentic's
chat title. Primary, solitary linked, and non-Git workspaces retain their
labels. Herdr keeps renamed workspaces in their existing Git worktree group
because renaming changes only the label. This is provider-independent and
covers embedded ACP providers that Herdr cannot detect as foreground terminal
agents. The installed Pi/Claude/Codex/OpenCode/Cursor integrations still cover
those harnesses when they run as standalone foreground processes; they are not
the authority for ACP children hosted inside Neovim.

`ctrl+f` opens the named **Workspace switcher** fzf popup modeled on the tmux
`manage_sessions` picker. All custom popups are declared as plugin panes, where
Herdr requires a title, so new popup commands cannot silently fall back to a
command-derived name. It lists every workspace except the current one and
repository grouping workspaces with linked children, ordered by the most recent
focus event in Herdr's server log. Each row is only the
status-colored workspace name; the popup previews the selected workspace's pane
and focuses it on Enter. `prefix+w` retains Herdr's native workspace navigation.
From any workspace, `prefix+shift+g` opens the creation/group picker, asking which
open worktree group should receive the linked worktree or offering **New session**.
New session prompts for the same repository argument as fish `clone` (for example
`owner/repo` or `owner/repo.git`), creates `~/projects/` if needed, and clones there
while streaming clone/setup output in the popup. It opens the bare repository
container as a non-focused group parent, then opens and focuses the default-branch
checkout as its linked child. If `~/projects/repo` already exists and its `origin`
matches, it opens that checkout instead of cloning; a different `origin` is an
error. Failures keep their output visible until Enter and
leave cloned files intact. This option remains available with no open groups.
Only repository base workspaces that actually have linked children appear among
the existing groups; a standalone Git workspace is not a group. If the current
workspace belongs to a group, that group is selected by
default (Enter accepts it; arrows or search choose another). Outside a group,
the selection starts empty and requires choosing an existing group or New session.
After selecting an existing group, it accepts a branch name or GitHub PR URL.
A PR URL must match one of the group's remotes; otherwise the popup switches to the
open group that has the PR's repository, or stops before fetching if none does.
A branch name fetches the default branch from `origin` before creating a focused
worktree from `origin/HEAD` in the chosen repository container (the directory
containing the shared Git directory). Named branches use a slash-to-hyphen slug
for their directory name. A URL such as `https://github.com/owner/repo/pull/123`
uses `gh` to resolve the PR's actual branch name, fetches that repository's PR
head (including fork PRs), and creates a focused worktree with that branch checked
out at the fetched commit, without switching any existing checkout. Like
`gh pr checkout`, the new branch tracks the PR head: `<remote>/<branch>` when a
remote points at the head repository, otherwise `refs/pull/<n>/head` on the PR's
repository. octo.nvim's `use_local_fs` relies on that upstream to recognize the
PR branch instead of asking to check it out again. An existing upstream is kept. The directory
name uses the same slash-to-hyphen slug as named branches. The PR lookup runs
through the Fish `gh` override in the selected group's checkout, so its `origin`
SSH alias selects the work/personal account. The caller's directory and directory
stack are restored even when authentication fails. The PR fetch pins the
GitHub HTTPS credential helper to the override per command (tools such as the
skills-marketplace bootstrap rerun `gh auth setup-git`, which resets the global
helper), so fetching a private PR uses that same account.
PR URLs with tab paths, query strings, or fragments are accepted; other URLs are
rejected. PR checkout does not require `origin/HEAD`. Leaving the branch name
empty asks for confirmation, then opens a detached worktree at the latest
default-branch commit in a unique directory. If `origin/HEAD` is missing for a
default-branch checkout, or any fetch fails, creation stops rather than using
a stale local commit. Git runs inside the popup rather than through
`herdr worktree create`, whose git process belongs to the Herdr server and keeps
running after the popup is cancelled. Ctrl-C or closing the popup during checkout
therefore stops git and leaves no partial worktree or new branch.

**stol groups.** When the group's checkout lives in a stol project
(`<STOL_ROOT>/projects/<name>/.repo`),
the popup creates worktrees with `stol new --existing <branch>` instead of
`git worktree add`, so they are reflinked from the `00-*` template (seconds, near-zero
disk) and named stol-style (`/` becomes `--`). Branches origin lacks are first created from
the fetched default branch (or PR head); templates are fast-forwarded to their upstream first
so new worktrees do not re-download changed blobs and LFS files. A template with an `index.lock`
stops creation, because stol would copy the lock into the new worktree. stol has no detached mode,
so an empty branch is rejected. Closing a stol worktree runs `stol rm <name> --force` (firing
the project's `pre-remove` hook; the fish `stol` wrapper links the shared, separately managed
`~/.config/stol/hooks` into projects without hooks) and never deletes a `00-*` template, only its workspace. `clone` and New
session refuse repos already managed by stol. Group anchors are opened on `.repo`, the only
non-linked checkout in a stol project. `prefix+shift+d` asks for confirmation, removes the checkout when
the active workspace is a linked worktree, and otherwise performs a normal
workspace close. Confirmed deletion selects the workspace immediately above it
in sidebar order, including the previous linked sibling rather than always the
group parent. Focus moves before closure because closing the workspace also
terminates its popup; a failed removal restores the original workspace. The first
sidebar row retains Herdr's native fallback because it has no row above it.
After a single explicit confirmation, linked worktrees are
removed with `--force`, which terminates pane processes and permanently deletes
uncommitted and ignored files; unsaved work is lost. This avoids a preliminary
unforced removal racing with active file writers. If Git has already discarded a
checkout's registration and its `.git` pointer is missing, an explicit force
confirmation can permanently delete the remaining checkout files and close the
workspace. This path requires matching linked-workspace metadata, a bare repo
key and successful Git registration check, with checkout and repo as canonical
siblings. Ambiguous paths, symlinks, lookup failures, and still-registered
checkouts are refused. When the `.git` pointer still verifies an unregistered
worktree, a separate explicit confirmation can remove its leftover directory
before closing the workspace. After a removal failure, the popup shows Herdr's
error message (or its non-JSON output) before any recovery prompt. Recovery
explains that Git has unregistered the checkout but files remain; a concurrent
writer can cause `Directory not empty`, but the cause is not assumed. If
ownership or Git state cannot be established, recovery is refused without further
filesystem deletion. If recovery is declined or fails, the popup asks you to
inspect the current checkout and workspace state before retrying. Other failures
keep the error visible until acknowledged. The custom
popups wrap long workspace names and confirmation messages; the workspace
preview clips wide
pane rows to fit without wrapping blank terminal padding. It sits beside the
workspace list on wide terminals and below it on narrow ones. Escape or Ctrl-C
cancels each one.

The local **Recent worktrees** plugin restores each group's child order from
its session's `herdr-server.log` on startup. Children without a recorded focus
keep their existing relative order; missing logs leave the order unchanged.
Afterward, focusing a linked worktree promotes it directly below its repository
parent. It polls every two seconds because Herdr 0.9.1 does not deliver
UI-driven focus changes to plugin event hooks. Top-level groups retain their
relative order. Its watcher starts on the next Herdr server startup after the
plugin is linked; reloading config does not start it.

## 0.9.1 support matrix

- CPU/disk/RAM status: **SUPPORTED / VALIDATED**.
- Cursor status: **SUPPORTED / VALIDATED**.
- Current-directory following and workspace switching: **SUPPORTED**.
- Navigation: **SUPPORTED**. Native Neovim navigation uses the
  `vim-herdr-navigation` plugin, pinned to reviewed MIT commit
  `79679dacc791f70fc34de8b29a3cf9706c0f5b2f`.
- Direct `ctrl+h/j/k/l` bindings use `~/.local/bin/herdr-navigate`, which preserves
  Vim split navigation and clears pane zoom immediately before crossing into another
  Herdr pane. At a pane edge, the helper wraps to the opposite edge. The
  `prefix+h/j/k/l` bindings are an explicit escape hatch for forced navigation
  through the same helper, clearing zoom even when Vim is active.
  Prefix-arrow bindings use the same forced navigation. There is no fallback path.
- Layout, focus, and cwds: **SUPPORTED NATIVELY** by Herdr session snapshots;
  autosave is part of the native session behavior.
- Persistence: **SUPPORTED NATIVELY** by session snapshots.
- Detach keeps running processes. A full Herdr restart restores the session
  shape and cwds, not processes.
- `pane_history = false`: **SUPPORTED** policy; no screen replay is configured.
- `resume_agents_on_restore = true`: eligible reported agent sessions can resume
  after a server restart; this does not restore Neovim state by itself.
- Native agent integrations: **SUPPORTED / VALIDATED** where installed. Current installed integration versions: pi v9, claude v10, codex v8, opencode v12, cursor v1.
- Plugins: **SUPPORTED** for navigation and visible-buffer jumping.
  `vim-herdr-navigation` is pinned to reviewed MIT commit
  `79679dacc791f70fc34de8b29a3cf9706c0f5b2f`. `herdr-leap` replaces
  `roy2220/easyjump.tmux` on `prefix+s` in its default one-pick jump mode and is
  pinned to reviewed MIT commit `be238808187636a080b46c547b95cbac9ee9988e`
  (version `0.2.1`). `herdr plugin list --json` reports each plugin's matching
  `requested_ref`, `resolved_commit`, version, enabled state, and actions.
  Plugins are managed outside chezmoi; no plugin code is vendored.
- Local mouse selection to clipboard write: **SUPPORTED / CONFIGURED** by
  Herdr's native `mouse_capture = true` and `copy_on_select = true` settings.
  ordinary paste remains terminal-native.
- remote image paste via Herdr remote attach is documented, but it is not
  enabled or validated here.
- Full local/SSH bidirectional text synchronization remains **UNVERIFIED / BLOCKED**
  pending a named remote target. No OSC52 fallback is configured; this is not a
  claim of full clipboard completion.
- TUI verification: CPU/disk/RAM rendering is visually verified. Cursor
  rendering is command-validated, not visually captured in the isolated HOME.
- Ghostty outer-split synchronization remains explicitly unresolved.
- Full SSH text clipboard remains explicitly unresolved.

Fish exposes `SSH_AUTH_SOCK` through a stable per-host path under `~/.ssh`.
Before entering Herdr, an interactive shell retargets that path to the current
inherited or forwarded agent socket. Herdr panes keep the stable path, so a new
SSH connection can replace the backing socket without restarting pane shells.
When no live inherited agent exists, fish starts one at the stable path. This is
the same indirection used for persistent tmux sessions; Herdr 0.9.1 does not
natively refresh client environment variables in its long-lived server.

`SSH_CONNECTION` is resolved per client instead of per host. Herdr allows
several simultaneous clients — a local terminal and an SSH attach can both be
connected — so a value recorded once at attach time describes the wrong client
as soon as another one arrives. `herdr-client-connection` inspects the live
client processes of this session and reports the `SSH_CONNECTION` of the one
whose input was read most recently: a local client's controlling tty or the
stdin pipe of a `herdr --remote` SSH bridge. On macOS, process and tty metadata
come from `ps` and `/dev`; a remote bridge's pipe has no equivalent to Linux's
`/proc/<pid>/fd/0` atime. A sole remote bridge is identifiable, but if it
shares a session with other clients, detection fails explicitly and callers
retain their last known `SSH_CONNECTION` rather than incorrectly clearing it.
A client running in a Rex block has no `SSH_CONNECTION`, because the Rex server
spawns its shell. The helper instead asks Rex which device owns the block and
reports that device's address in the same format; if Rex cannot answer,
detection fails and callers retain their last known value.
Pane shells adopt confirmed changes at startup and before every command, and
the focused Neovim polls every second while background workspaces pause polling.
Tools that branch on `SSH_CONNECTION` — `wl-paste` reading
the macOS clipboard, `wl-copy` writing it, `osc52_copy` choosing a passthrough — therefore target the
machine the user is actually sitting at.

Fish shells discard an inherited `TMUX`/`TMUX_PANE` pair only when the
referenced tmux socket is already gone. This prevents commands and prompt hooks
from repeatedly trying a stale migration/test socket while preserving live
nested tmux sessions.

The configuration intentionally contains no tmux fallback, no external picker,
no process replay or screen replay. Eligible reported agents can resume from
saved sessions; native integrations use no fallback path.
