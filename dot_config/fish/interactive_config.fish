function fish_greeting
    # Only print fortune if it exists.
    if command -q fortune
    else
        return 0
    end
    # Print empty line for some top "padding"
    echo
    set_color yellow
    fortune
    set_color normal
end

# Enable vim keybindings
set -g fish_key_bindings fish_vi_key_bindings
# Bar cursor for insert mode
set -g fish_cursor_insert line blink
# Block cursor for normal and visual mode
set -g fish_cursor_default block blink
# Underline cursor for replace mode
set -g fish_cursor_replace_one underscore blink
set -g fish_cursor_replace underscore blink
# Force cursor for tmux (since it is supported).
set -g fish_vi_force_cursor 1

# Allow mouse and ansi colors for less
set -gx LESS "--mouse --wheel-lines=3 -R"

# Make null color more visible.
set -gx JQ_COLORS "0;36:0;39:0;39:0;39:0;32:1;39:1;39"

# stol's scd needs to cd the calling shell, so it is a sourced function.
if test -f $HOME/.local/share/stol/stol.fish
    source $HOME/.local/share/stol/stol.fish
end

source $HOME/.config/fish/completion_utils.fish

# A pane keeps its tty for life; pinentry needs it to prompt for GPG passphrases.
set -gx GPG_TTY (tty)

# Keep one stable agent socket path across tmux and Herdr sessions. Outside
# Herdr, retarget it to the current forwarded agent before attaching.
set -l stable_ssh_auth_sock $HOME/.ssh/ssh-agent.$hostname.sock
if set -q SSH_AUTH_SOCK; and not set -q HERDR_ENV; and test "$SSH_AUTH_SOCK" != "$stable_ssh_auth_sock"; and test -S "$SSH_AUTH_SOCK"
    mkdir -p $HOME/.ssh
    # Publish atomically so concurrent shell startups cannot claim the path between unlink and ln.
    set -l pending_ssh_auth_sock "$stable_ssh_auth_sock".$fish_pid
    ln -s "$SSH_AUTH_SOCK" "$pending_ssh_auth_sock"; and mv -f "$pending_ssh_auth_sock" "$stable_ssh_auth_sock"
end
set -gx SSH_AUTH_SOCK $stable_ssh_auth_sock
ssh-add -l &>/dev/null
if test $status -ge 2
    rm -f $SSH_AUTH_SOCK
    ssh-agent -a $SSH_AUTH_SOCK &>/dev/null
end

# Add ghostty completions
set -l GHOSTTY_COMPLETION_PATH /Applications/Ghostty.app/Contents/Resources/fish/vendor_completions.d/ghostty.fish
if test -e $GHOSTTY_COMPLETION_PATH
    rm -f $HOME/.config/fish/completions/ghostty.fish
    cp $GHOSTTY_COMPLETION_PATH $HOME/.config/fish/completions/ghostty.fish
end

# Add multiplexer variables to fish before a command is executed.
if set -q HERDR_ENV; and not set -q TMUX
    sync_herdr_ssh_connection
end
function refresh_multiplexer_vars --on-event fish_preexec
    if set -q TMUX
        set -e SSH_CONNECTION
        set -e SSH_TTY
        set -e SSH_AUTH_SOCK
        tmux showenv | string replace -rf '^((?:WAYLAND_DISPLAY|SSH_CONNECTION|SSH_TTY|SSH_AUTH_SOCK).*?)=(.*?)$' 'set -gx $1 "$2"' | source
    else if set -q HERDR_ENV
        sync_herdr_ssh_connection
    end
end

# OS Specific
set -l os (uname -s)
# WSL
if string match -q -- '*WSL2*' (uname -a)
    set -gx BROWSER "/mnt/c/Program\ Files/Mozilla\ Firefox/firefox.exe"
else if test $os = Darwin
    # Let Launch Services resolve the current default browser when opening a URL.
    set -gx BROWSER /usr/bin/open
end

# Set default editor to neovim.
set -gx EDITOR nvim
set -gx VISUAL nvim
set -gx SUDO_EDITOR nvim

# How many commands to wait before removing bad commands from shell history.
# Reference: https://github.com/meaningful-ooo/sponge#-adjusting-delay
set -gx sponge_delay 10
set -gx sponge_successful_exit_codes 0 127 141

# Reset tmux pane navigation vars left over from interrupted commands (e.g. fzf, lazygit).
# Neovim re-sets these immediately via VimEnter + polling, so this is safe.
if set -q TMUX
    function _reset_tmux_nav_vars --on-event fish_prompt
        set -l pane_id (tmux display-message -p -F "#{pane_id}")
        tmux set-option -t $pane_id -p -u @disable_vertical_pane_navigation 2>/dev/null
        tmux set-option -t $pane_id -p -u @disable_horizontal_pane_navigation 2>/dev/null
    end

    # Make Ctrl-H work in tmux pane navigation.
    bind -M insert \ch "tmux select-pane -L"
end

# History search.
bind -M insert \cp history-search-backward
bind -M insert \cn history-search-forward
bind -M visual \cp history-search-backward
bind -M visual \cn history-search-forward

# Easier autocomplete.
bind -M insert \cy accept-autosuggestion

# Fix gopls install for nvim.
# Reference: https://stackoverflow.com/questions/54415733/getting-gopath-error-go-cannot-use-pathversion-syntax-in-gopath-mode-in-ubun
set -gx GO111MODULE on

# Use .gitignore for fzf
set -gx FZF_DEFAULT_COMMAND 'fd --type f --hidden --exclude .git --follow'
set -gx FZF_CTRL_T_COMMAND "command fd --follow \$dir --type f --hidden --exclude .git 2> /dev/null | sed '1d; s#^\./##'"
set -gx FZF_ALT_C_COMMAND 'fd --type d --hidden --exclude .git --follow'

source $HOME/.config/fish/fzf-key-bindings.fish

set -gx RIPGREP_CONFIG_PATH $HOME/.config/ripgrep.rc

set -gx BOB_CONFIG $HOME/.config/bob/config.json

# apt aliases
abbr -a aptupd "sudo nala update"
abbr -a aptupgd "sudo nala upgrade"
abbr -a aptinst "sudo nala install"
abbr -a aptrm "sudo nala remove"

# git aliases
abbr -a gcom "git checkout master"
abbr -a gpo "git pull -S origin"
abbr -a gp "git push"
abbr -a gpf "git push --force-with-lease"
abbr -a gcm "git commit -S -m"
abbr -a gca "git commit -S --amend --no-edit"
abbr -a ga "git add"
abbr -a gst "git status --short"
abbr -a gco "git checkout"
abbr -a gbd "git branch -d"
abbr -a gbl "git branch -l"
abbr -a gsp "git stash push"
abbr -a gspo "git stash pop"
abbr -a gsl "git stash list"
abbr -a gsd "git stash drop"
abbr -a gsa "git stash apply"
abbr -a gcp "git cherry-pick -S"
abbr -a nuke 'git rm --cached -r .; and GIT_LFS_SKIP_SMUDGE=1 git reset --hard'
abbr -a gcn --set-cursor --function __cmp_gcn
abbr -a gpu --function __cmp_gpu
abbr -a gaa "git add (git rev-parse --show-toplevel)"
abbr -a gpl --function __cmp_gpl
abbr -a gcnm --set-cursor --function __cmp_gcnm
abbr -a gpm --function __cmp_gpm
abbr -a gr --function __cmp_gr
abbr -a glog 'git log --graph --pretty=\'%Cred%h%Creset -%C(yellow)%d%Creset %s %Cgreen(%cr) %C(bold blue)<%an>%Creset\''
abbr -a lg lazygit

# Starship
abbr -a p "starship prompt"
set -gx STARSHIP_LOG error

# Don't accidentally run vim
abbr -a vim nvim
abbr -a vi nvim
abbr -a v nvim
abbr -a va "nvim -c AgenticFullscreen"

# Got into a broken state once when didn't detach client. Keeping this here in case it happens again.
# abbr -a t "tmux detach-client; and tmux attach; or tmux"
# abbr -a ta "tmux attach -d -t"
abbr -a t "tmux attach; or tmux"
abbr -a ta "tmux attach -t"

abbr -a sofi "source $HOME/.config/fish/config.fish"
abbr -a cheznous "chezmoi git pull -- --rebase; and chezmoi merge-all"
abbr -a chezvous "chezmoi git pull -- --rebase; and chezmoi --interactive apply"
abbr -a ce "chezmoi edit"
abbr -a ca "chezmoi re-add"

# VSCode shell integration
string match -q "$TERM_PROGRAM" vscode
and source (code --locate-shell-integration-path fish)

# ROS setup
if test -e /opt/ros/noetic/setup.bash
    bass source /opt/ros/noetic/setup.bash
end

# The next line updates PATH for the Google Cloud SDK.
if test -f '/Users/petercardenas/google-cloud-sdk/path.fish.inc'
    source '/Users/petercardenas/google-cloud-sdk/path.fish.inc'
end
