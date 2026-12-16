function __cmp_gpm
    set -l main_remote (git config --get branch.main.remote)
    set -l master_remote (git config --get branch.master.remote)
    if test -z "$main_remote" -a -z "$master_remote"
        return
    end
    # Default to main remote if both are configured
    set -l default_branch
    set -l default_remote
    if test -n "$main_remote"
        set default_branch main
        set default_remote "$main_remote"
    else
        set default_branch master
        set default_remote "$master_remote"
    end
    # Rebase onto the remote-tracking ref: fetching into the local default branch
    # fails when another worktree has it checked out.
    set -l cmd "git fetch $default_remote $default_branch && git rebase $default_remote/$default_branch"
    echo $cmd
end
