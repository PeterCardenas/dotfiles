function herdr_new_session --description 'Focus a repo checkout in Herdr, cloning it into ~/projects if needed' -a repo
    command mkdir -p "$HOME/projects"; or return 1
    cd "$HOME/projects"; or return 1
    set -l name (string replace -r '\.git$' '' -- (path basename -- "$repo"))
    set -l reused false
    if test -n "$name"; and test -e "$name/.git"
        # Same directory name does not mean same repository; forks and unrelated repos must not be opened by mistake.
        set -l origin (command git -C "$name" config --get remote.origin.url)
        set -l wanted (string lower -- (string replace -r '\.git$' '' -- "$repo"))
        set -l actual (string lower -- (string match -gr '([^/:]+/[^/]+?)(?:\.git)?/?$' -- "$origin"))
        if test "$actual" != "$wanted"
            printf '%s already exists with a different origin: %s\n' "$PWD/$name" "$origin" >&2
            return 1
        end
        cd "$name"; or return 1
        set reused true
    else
        # Run in this shell, not a substitution, so clone output streams into the popup.
        clone "$repo"; or return $status
    end
    set -l checkout "$PWD"
    set -l common_dir (command git rev-parse --path-format=absolute --git-common-dir); or return 1
    set -l is_bare (command git --git-dir="$common_dir" rev-parse --is-bare-repository); or return 1
    if test "$reused" = false; and test "$is_bare" != true
        printf '%s\n' 'Expected clone to create a bare repository; no workspace was created.' >&2
        return 1
    end
    set -l container (path dirname "$common_dir")
    set -l workspace
    if test "$reused" = true
        set -l workspaces (command herdr workspace list); or return 1
        set workspace (printf '%s\n' "$workspaces" | jq -r --arg key "$common_dir" '
            first(.result.workspaces[] | select(.worktree.repo_key == $key and .worktree.is_linked_worktree == false) | .workspace_id)')
        # A regular clone is its own checkout, so there is no linked child to open.
        if test "$is_bare" != true
            printf 'Opening existing clone %s\n' "$container" >&2
            if test -n "$workspace"
                command herdr workspace focus "$workspace"
            else
                command herdr workspace create --cwd "$container" --label "$name" --focus
            end
            return
        end
        set -l default_branch (command git symbolic-ref --short HEAD); or return 1
        set checkout "$container/$default_branch"
        printf 'Opening existing clone %s\n' "$checkout" >&2
    end
    if test -z "$workspace"
        # The bare container is the group parent; opening the checkout links it as a child.
        set -l created (command herdr workspace create --cwd "$container" --label (path basename "$container") --no-focus); or return 1
        set workspace (printf '%s\n' "$created" | jq -r '.result.workspace.workspace_id // empty'); or return 1
    end
    test -n "$workspace"; or return 1
    if not command herdr worktree open --workspace "$workspace" --path "$checkout" --focus
        printf 'Checkout remains at %s; repository workspace is %s.\n' "$checkout" "$workspace" >&2
        return 1
    end
end
