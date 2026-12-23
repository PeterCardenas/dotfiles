function gh
    set -l gh_user (gh-user-for $argv)
    if test $status -ne 0
        command gh $argv
        return
    end
    set -l gh_token (command gh auth token --user $gh_user)
    if test $status -ne 0
        print_error "Failed to get gh token for user $gh_user"
        return 1
    end
    print_info "Running for $gh_user"
    env GH_TOKEN=$gh_token gh $argv
end
