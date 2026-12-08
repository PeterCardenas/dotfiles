---
name: minimize-git-diff
description: "Keep code changes and PR diffs small, focused, and reviewable. Use when the user asks to minimize, shrink, clean up, or simplify a diff; says a PR has too much churn, noise, or line count, or looks like files were deleted and re-added; asks why something unrelated changed; or asks to move, rename, reformat, migrate a formatter or linter, regenerate files, or split a PR without inflating the diff. Also use before committing or pushing any multi-file change. Not for just viewing a diff or comparing two refs."
---

# Minimize Git Diff

The diff is what a reviewer reads. Every hunk should trace back to the request. This skill is about removing noise, not hiding real changes. Never trade a root-cause fix, required cleanup, or correct docs for a smaller line count.

For pushing, rebasing, or splitting PR stacks, also use `pr-branch-ops`. For choosing the smallest code solution, use `ponytail`. This skill covers how that solution shows up in the diff.

## Workflow

1. **Measure against the real base** (merge base for PRs, `HEAD` for uncommitted work):
   ```bash
   git diff -M --stat origin/base...HEAD
   git diff -M --summary origin/base...HEAD
   git diff -M -w --stat origin/base...HEAD
   ```
   In the `--summary` output, a `delete` and a `create` of similar files means rename detection failed. If `-w` shrinks a file's count, that file has whitespace or indentation churn. Report generated files (lockfiles, snapshots, codegen) separately from hand-written code.
2. **Sort every hunk** into one of four groups: *required* (needed for the request), *mechanical* (path or import updates the change forces), *noise* (same behavior, different text), or *unrelated* (another concern). Use `git diff --color-moved=dimmed-zebra` to spot moved blocks.
3. **Remove noise and unrelated hunks.** For a heavily rewritten file, restore it and reapply only the needed edits:
   ```bash
   git show origin/base:old/path > new/path
   ```
   This is faster and more reliable than editing noise out by hand.
4. **Verify and report.** Rerun the targeted tests. Report the diff stat before and after, and give a one-line reason for any hunk that still looks surprising.

## Strategies by Churn Source

### Moves and renames
- Use `git mv`. Never copy a file and then delete the original.
- Git pairs a deleted file with an added file only when they are about 50% or more similar. When splitting a file, rename it to whichever new file inherits most of its content, then create the smaller files. In one past PR, this cut the diff from 735 additions and 641 deletions to 338 and 244.
- When moving a file and making large edits, commit the pure move first, then the edits.
- Nearly identical files (such as duplicate tests in two directories) can be matched to the wrong partner. Check the `rename from/to` lines.

### Indentation and wrapping
- Don't wrap an existing block in a new scope, conditional, or HOC if that reindents it. Add an inner function or variable, or a thin outer wrapper (for example, internal `FooImpl` plus an exported `forwardRef` wrapper), so existing lines stay in place.
- In conditional JSX, put the condition around the smallest region that differs. Don't duplicate the whole element in both branches of a ternary. Note that changing the wrapper element type resets descendant state.

### Formatting and ordering
- Format only the lines you touched. Don't run a formatter across the repo or on untouched files. Never reformat lockfiles or generated files (for example, `lazy-lock.json`).
- Don't reorder imports, object keys, functions, or helpers. Keep moved or restored helpers in their original location.
- When adopting a formatter or linter, configure it to match the current output. Measure the changed-file count for each candidate before choosing (in one case, `eslint-plugin-perfectionist` changed 0 files and a Prettier sort plugin changed 1,681). Turn off the rules that cause the most churn, such as import or `package.json` sorting, and limit the rollout's scope. Point out any diff that fixes a real problem instead of hiding it.

### Prose and docs
- Don't rewrap paragraphs or reword sentences that are still true. Edit only the sentences your change makes false.
- Historical docs such as plans, changelogs, and ADRs keep their wording. Only mechanical path fixes are allowed.

### Code shape
- Reuse existing functions by passing them in. Don't add adapter closures or wrapper structs, and keep data-structure shapes such as map layouts unchanged.
- Don't change public APIs or exported types to fit an internal need. Add an internal component or helper instead.
- Don't add flags, options, aliases, or config that the request doesn't need.
- Delete styling or code that has no effect (a `transition` with nothing to animate, a `pointer-events: none` nothing relies on). Prove it has no effect first, and keep needed resets, flex sizing, and focus styles.

### Generated output and tooling side effects
- Commit only regenerated files that your change actually affects. If a validation step rebuilds unrelated outputs, restore them afterward.
- Run generators like Gazelle without editing shared root config. If they cause churn across the repo, revert it rather than adding `# keep` workarounds.
- Lockfile churn follows the dependencies you add. Remove redundant direct dependencies (for example, a package another dependency already provides) and explain what's left.
- If many snapshots change because of a font or asset swap, look for a version that renders identically (for example, generate static instances from the existing font) before accepting the churn. Report the measured pixel or file counts.
- Put screenshots and recordings in the PR description, not in committed binary files.

### Scope
- If CI needs an unrelated fix, call it out and split it into its own PR or commit. Don't silently mix it in.
- Look for accidental edits: sed side effects in comments or strings, debug or test scaffolding, stray `.gitignore` lines.
- When rewriting history, start from the earliest affected commit, not the whole history, and keep commit signatures.

## Don't Over-Minimize

- Delete code your change makes dead, even though it adds lines to the diff.
- Fix docs that your change makes false.
- When you can't avoid a large mechanical change, such as a lockfile, generated code, or one rename, say so with numbers.
