function herdr_new_worktree --description "Create a Herdr worktree in a chosen repository group"
    if not set -q HERDR_ACTIVE_WORKSPACE_ID
        printf '%s\n' 'No active Herdr workspace in popup context.' >&2
        return 1
    end

    set -l workspaces (command herdr workspace list); or return 1
    # A Git checkout alone is not a sidebar group; only bases with linked children qualify.
    set -l group_ids (printf '%s\n' "$workspaces" | jq -r '
        .result.workspaces as $all | $all[] | . as $base
        | select(.worktree.is_linked_worktree == false and .worktree.repo_key != null)
        | select(any($all[]; .worktree.repo_key == $base.worktree.repo_key and .worktree.is_linked_worktree == true))
        | .workspace_id')
    set -l groups
    for id in $group_ids
        set -l listing (command herdr worktree list --workspace "$id" 2>/dev/null); or continue
        set -l checkout (printf '%s\n' "$listing" | jq -r '.result.source.source_checkout_path // empty')
        test -n "$checkout"; or continue
        set -l label (printf '%s\n' "$workspaces" | jq -r --arg id "$id" '.result.workspaces[] | select(.workspace_id == $id) | .label')
        set -a groups (printf '%s\t%s — %s' "$id" "$label" "$checkout")
    end

    set -l active_listing (command herdr worktree list --workspace "$HERDR_ACTIVE_WORKSPACE_ID" 2>/dev/null)
    set -l default_group (printf '%s\n' "$active_listing" | jq -r '.result.source.source_workspace_id // empty' 2>/dev/null)
    if contains -- "$default_group" $group_ids
        set groups (string match -- "$default_group"\t'*' $groups) (string match -v -- "$default_group"\t'*' $groups)
    else
        set -p groups (printf '\tChoose a group')
    end
    set -a groups (printf ':new-session\tNew session')
    printf '%s\n' 'Group: choose a repository or New session (Enter to continue; Escape to cancel)' >&2
    set -l choice (printf '%s\n' $groups | fzf --no-sort --layout=reverse --delimiter='\t' --with-nth=2 --prompt='Group> '); or return
    set -l group (string match -r '^[^\t]+' -- "$choice")
    # The placeholder row has no id; picking it is a cancel, not an error.
    test -n "$group"; or return 130
    if test "$group" = :new-session
        set -l repo (herdr_popup_read 'Repo to clone into ~/projects (same argument as clone, e.g. owner/repo):'); or return
        set repo (string trim -- "$repo")
        test -n "$repo"; or return 130
        herdr_new_session "$repo"
        return
    end

    set -l listing (command herdr worktree list --workspace "$group"); or return 1
    set -l checkout (printf '%s\n' "$listing" | jq -r '.result.source.source_checkout_path // empty')
    if test -z "$checkout"
        printf 'Group %s has no source checkout.\n' "$group" >&2
        return 1
    end
    set -l stol_project (stol_project_dir "$checkout")
    set -l branch_prompt 'Branch name: (or GitHub PR URL; empty for detached default commit)'
    if test -n "$stol_project"
        set branch_prompt 'Branch name: (or GitHub PR URL)'
    end
    set -l branch (herdr_popup_read $branch_prompt); or return
    set branch (string trim -- "$branch")
    if test -n "$stol_project"; and test -z "$branch"
        # stol new reflinks a template and checks out a branch; it has no detached mode.
        printf '%s\n' 'stol worktrees need a branch name or GitHub PR URL.' >&2
        return 1
    end

    set -l base
    set -l default_name
    set -l head_repo
    set -l pull_request (string match -gr '^https://github\.com/([^/]+/[^/]+)/pull/([1-9][0-9]*)(?:[/?#].*)?$' -- "$branch")
    if test (count $pull_request) -eq 2
        # Fetching a PR into an unrelated repository downloads its whole history there, and skips stol when only the PR's repo uses it.
        if not herdr_checkout_has_github_repo "$checkout" "$pull_request[1]"
            set -l selected_checkout "$checkout"
            set checkout
            for id in $group_ids
                set listing (command herdr worktree list --workspace "$id" 2>/dev/null); or continue
                set -l candidate (printf '%s\n' "$listing" | jq -r '.result.source.source_checkout_path // empty')
                if test -n "$candidate"; and herdr_checkout_has_github_repo "$candidate" "$pull_request[1]"
                    set group "$id"
                    set checkout "$candidate"
                    break
                end
            end
            if test -z "$checkout"
                printf 'PR belongs to %s, but %s has no remote for it and no open group does.\n' "$pull_request[1]" "$selected_checkout" >&2
                return 1
            end
            set stol_project (stol_project_dir "$checkout")
            printf 'PR belongs to %s; using its group at %s.\n' "$pull_request[1]" "$checkout" >&2
        end
        # gh selects its account from origin; restore the caller's directory even if auth fails.
        pushd "$checkout" >/dev/null; or return 1
        set -l pull_request_head (gh pr view "https://github.com/$pull_request[1]/pull/$pull_request[2]" \
            --json headRefName,headRepository --jq '.headRefName, (.headRepository.nameWithOwner // "")')
        set -l gh_status $status
        popd >/dev/null
        test "$gh_status" -eq 0; or return 1
        set branch $pull_request_head[1]
        set head_repo $pull_request_head[2]
        git check-ref-format --branch "$branch" >/dev/null; or return 1
    else if string match -q '*://*' -- "$branch"
        printf '%s\n' 'Expected a branch name or GitHub PR URL (https://github.com/owner/repo/pull/123).' >&2
        return 1
    end

    # Git allows a branch in only one worktree, so reuse that checkout's workspace instead of failing.
    if test -n "$branch"; and contains -- "branch refs/heads/$branch" (git -C "$checkout" worktree list --porcelain)
        printf 'Branch %s is already checked out; switching to its workspace.\n' "$branch" >&2
        herdr_worktree_command open --workspace "$group" --branch "$branch" --focus
        return
    end

    if test (count $pull_request) -eq 2
        # Fetch the PR ref from its URL's repository, including fork PRs, without switching an existing checkout.
        # Tools like the skills-marketplace bootstrap rerun `gh auth setup-git`, resetting the global helper to raw gh
        # (wrong account for private repos), so pin the account-selecting gh override for this fetch.
        git -C "$checkout" -c credential.https://github.com.helper= -c "credential.https://github.com.helper=!fish -c 'gh auth git-credential \$argv'" \
            fetch "https://github.com/$pull_request[1].git" "refs/pull/$pull_request[2]/head"; or return 1
        set base (git -C "$checkout" rev-parse --verify FETCH_HEAD); or return 1
    else
        set base (git -C "$checkout" symbolic-ref --quiet --short refs/remotes/origin/HEAD 2>/dev/null)
        if not string match -qr '^origin/.+' -- "$base"
            printf '%s\n' 'Cannot determine origin default branch (origin/HEAD is missing).' >&2
            return 1
        end
        if test -z "$branch"
            set -l confirmation (herdr_popup_read "Use latest $base commit without a branch? [y/N]"); or return
            test (string lower -- (string trim -- "$confirmation")) = y; or return 130
        end

        set default_name (string replace 'origin/' '' -- "$base")
        git -C "$checkout" fetch origin "$default_name"; or return 1
    end

    if test -n "$stol_project"
        herdr_stol_new_worktree "$group" "$stol_project" "$branch" "$base"; or return
        if test (count $pull_request) -eq 2
            herdr_track_pull_request_branch "$checkout" "$branch" "$pull_request[1]" "$pull_request[2]" "$head_repo"
        end
        return
    end

    set -l common_dir (git -C "$checkout" rev-parse --path-format=absolute --git-common-dir 2>/dev/null)
    test -n "$common_dir"; or return 1
    set -l worktree_dir (path dirname "$common_dir")
    if test -n "$branch"
        set -l worktree_path "$worktree_dir"/(string replace --all / - -- "$branch")
        herdr_add_branch_worktree "$checkout" "$branch" "$base" "$worktree_path"; or return 1
        if test (count $pull_request) -eq 2
            herdr_track_pull_request_branch "$checkout" "$branch" "$pull_request[1]" "$pull_request[2]" "$head_repo"
        end
        if not herdr_worktree_command open --workspace "$group" --path "$worktree_path" --focus
            printf 'Checkout remains at %s\n' "$worktree_path" >&2
            return 1
        end
    else
        set -l default_slug (string replace --all / - -- "$default_name")
        set -l worktree_path (command mktemp -d "$worktree_dir/$default_slug-XXXXXX"); or return 1
        if not git -C "$checkout" worktree add --detach "$worktree_path" "$base"
            command rmdir "$worktree_path" 2>/dev/null
            return 1
        end
        if not herdr_worktree_command open --workspace "$group" --path "$worktree_path" --focus
            printf 'Detached checkout remains at %s\n' "$worktree_path" >&2
            return 1
        end
    end
end

function herdr_add_branch_worktree --description 'Add a worktree for a new or existing local branch' -a checkout branch base worktree_path
    # `herdr worktree create` runs git in the Herdr server, where it outlives a cancelled popup. Run here, git gets
    # the popup's Ctrl-C or hangup and removes its partial worktree itself.
    if git -C "$checkout" show-ref --verify --quiet "refs/heads/$branch"
        git -C "$checkout" worktree add "$worktree_path" "$branch"
        return
    end
    git check-ref-format --branch "$branch" >/dev/null; or return 1
    # `worktree add -b` creates the branch before the slow checkout, so cancelling would leave the branch behind.
    git -C "$checkout" worktree add --detach "$worktree_path" "$base"; or return 1
    if not git -C "$worktree_path" switch --quiet --create "$branch" "$base"
        git -C "$checkout" worktree remove "$worktree_path"
        return 1
    end
end

function herdr_track_pull_request_branch --description 'Give a PR branch the upstream gh pr checkout would' -a checkout branch base_repo pr_number head_repo
    # octo.nvim's use_local_fs only treats the checkout as the PR branch when its upstream names the PR head;
    # without one, every review asks to check the PR out again. Keep an upstream that already exists (stol sets origin's).
    git -C "$checkout" config --get "branch.$branch.merge" >/dev/null; and return 0
    set -l remote (herdr_github_repo_remote "$checkout" "$head_repo")
    if test -n "$remote"
        # The pinned helper matches the PR fetch: a raw `gh auth setup-git` helper picks the wrong account for private repos.
        git -C "$checkout" -c credential.https://github.com.helper= -c "credential.https://github.com.helper=!fish -c 'gh auth git-credential \$argv'" \
            fetch "$remote" "+refs/heads/$branch:refs/remotes/$remote/$branch"
        and git -C "$checkout" branch --quiet --set-upstream-to="$remote/$branch" "$branch"
        and return 0
        printf 'Could not track %s/%s; tracking the PR ref instead.\n' "$remote" "$branch" >&2
    end
    # Same as gh pr checkout when the head repository (a fork, or a deleted branch) has no usable remote.
    git -C "$checkout" config "branch.$branch.remote" "https://github.com/$base_repo.git"
    and git -C "$checkout" config "branch.$branch.merge" "refs/pull/$pr_number/head"
    or printf 'Could not set an upstream for %s; octo.nvim will offer to check the PR out.\n' "$branch" >&2
end

function herdr_github_repo_remote --description 'Print the first remote of a checkout whose URL is the GitHub owner/repo' -a checkout repo
    test -n "$repo"; or return 1
    for entry in (git -C "$checkout" config --get-regexp '^remote\..*\.url$')
        set -l parts (string match -gr '^remote\.(.+)\.url (.*)$' -- "$entry"); or continue
        set -l remote_repo (string match -gr 'github\.com[:/]+([^/]+/[^/]+?)(?:\.git)?/?$' -- "$parts[2]"); or continue
        if test (string lower -- "$remote_repo") = (string lower -- "$repo")
            printf '%s\n' "$parts[1]"
            return 0
        end
    end
    return 1
end

function herdr_checkout_has_github_repo --description 'Check whether any remote of a checkout is the GitHub owner/repo' -a checkout repo
    # Any remote counts, so a fork's group accepts PR URLs from its upstream.
    herdr_github_repo_remote "$checkout" "$repo" >/dev/null
end

function herdr_stol_new_worktree --description 'Create a branch worktree with stol and open it in a Herdr group' -a group project branch base focus
    # Agent handoffs pass --no-focus so they do not pull the user out of their workspace.
    test -n "$focus"; or set focus --focus
    set -l repo "$project/.repo"
    # Templates are what stol new reflinks; a stale one makes every worktree re-download changed blobs and LFS files.
    for template in "$project"/00-*
        git -C "$template" merge --ff-only --quiet '@{upstream}' >/dev/null 2>&1
        or printf 'Could not fast-forward stol template %s; the new worktree will update it itself.\n' "$template" >&2
        # stol new copies the template's Git dir, lock included, leaving a half-created worktree whose reset fails.
        set -l template_lock (git -C "$template" rev-parse --path-format=absolute --git-path index.lock); or return 1
        if test -e "$template_lock"
            printf 'stol template %s is locked by another git process, or by a stale lock: %s\n' "$template" "$template_lock" >&2
            printf 'Find its owner with: fuser -v %s\n' (string escape -- "$template_lock") >&2
            return 1
        end
    end
    # stol new --existing tracks origin/<branch> itself; only branches origin lacks need a local start point.
    if not git -C "$repo" show-ref --verify --quiet "refs/heads/$branch"; and not git -C "$repo" ls-remote --exit-code --heads origin "$branch" >/dev/null
        git -C "$repo" branch --no-track "$branch" "$base"; or return 1
    end
    # stol new must run from the project dir; derive STOL_ROOT from it so popups need no inherited env.
    pushd "$project" >/dev/null; or return 1
    set -lx STOL_ROOT (path dirname (path dirname "$project"))
    set -l worktree_path (stol new --existing "$branch")
    set -l stol_status $status
    popd >/dev/null
    test $stol_status -eq 0; or return $stol_status
    if not test -d "$worktree_path"
        printf 'stol new did not report a worktree path (got: %s).\n' "$worktree_path" >&2
        return 1
    end
    herdr_worktree_command open --workspace "$group" --path "$worktree_path" $focus
end

function herdr_worktree_command --description 'Run a herdr worktree subcommand and print only its readable error'
    set -l output (command herdr worktree $argv 2>&1 | string collect)
    set -l command_status $pipestatus[1]
    if test $command_status -ne 0
        herdr_error_message "$output" >&2
    end
    return $command_status
end
