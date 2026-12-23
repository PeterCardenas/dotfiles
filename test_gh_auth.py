"""GitHub consumers use the Fish account-selection override, without real credentials."""
import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).parent
FUNCTIONS = ROOT / "dot_config/fish/functions"
AGENT_BIN = ROOT / "dot_local/private_share/agent-bin"


class GhAuthTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.bin = self.home / "bin"
        self.bin.mkdir()
        config = self.home / ".config/fish"
        config.mkdir(parents=True)
        (config / "functions").symlink_to(FUNCTIONS, target_is_directory=True)
        self.env = {
            **os.environ,
            "HOME": str(self.home),
            "XDG_CONFIG_HOME": str(self.home / ".config"),
            "PATH": f"{self.bin}:{os.environ['PATH']}",
            "GIT_CONFIG_GLOBAL": str(ROOT / ".chezmoitemplates/git-config"),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_TERMINAL_PROMPT": "0",
            "GH_CONFIG_DIR": str(self.home / ".config/gh"),
            "GH_TOKEN": "unselected-test-token",
            # Stands in for the account mapping another dotfiles source adds to git config.
            "GIT_CONFIG_COUNT": "2",
            "GIT_CONFIG_KEY_0": "gh-account.alt-github.com.user",
            "GIT_CONFIG_VALUE_0": "alt-user",
            "GIT_CONFIG_KEY_1": "gh-account.AltOrg.user",
            "GIT_CONFIG_VALUE_1": "alt-user",
            "GITHUB_TOKEN": "unselected-test-token",
        }
        self.repo = self.home / "repo"
        subprocess.run(["git", "init", "-q", str(self.repo)], env=self.env, check=True)
        self.executable("gh", '''case "$1 $2" in
  'auth token')
    [ "$FAIL_AUTH" != 1 ] || exit 1
    if [ -n "$4" ]; then printf 'token-%s\n' "$4"; else printf '%s\n' "$GH_TOKEN"; fi ;;
  'auth git-credential')
    [ "$3" = get ] || exit 1
    IFS= read -r protocol
    [ "$protocol" = protocol=https ] || exit 1
    printf 'username=test-user\npassword=%s\n' "$GH_TOKEN" ;;
  *) printf 'token=%s\n' "${GH_TOKEN-active}" ;;
esac
''')
        self.install(ROOT / "dot_local/bin/executable_gh-user-for", self.bin / "gh-user-for")
        self.agent_bin = self.home / ".local/share/agent-bin"
        self.agent_bin.mkdir(parents=True)
        self.install(AGENT_BIN / "executable_gh", self.agent_bin / "gh")
        self.executable("bob", 'printf "%s\\n" "$GITHUB_TOKEN"\n')

    def install(self, source, target):
        target.write_text(source.read_text())
        target.chmod(0o755)

    def executable(self, name, script):
        path = self.bin / name
        path.write_text("#!/bin/sh\n" + script)
        path.chmod(0o755)

    def select_remote(self, alias):
        subprocess.run(["git", "-C", str(self.repo), "config", "remote.origin.url", f"{alias}:owner/repo"], env=self.env, check=True)

    def test_bob_gets_token_through_gh_override(self):
        for alias, user in (("alt-github.com", "alt-user"), ("personal-github.com", "PeterCardenas")):
            with self.subTest(alias=alias):
                self.select_remote(alias)
                result = subprocess.run(["fish", "--no-config", "-c", f"set fish_function_path {FUNCTIONS} $fish_function_path; bob --version"], cwd=self.repo, env=self.env, text=True, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.strip(), f"token-{user}")

    def test_bob_does_not_run_if_account_token_lookup_fails(self):
        self.select_remote("alt-github.com")
        result = subprocess.run(["fish", "--no-config", "-c", f"set fish_function_path {FUNCTIONS} $fish_function_path; bob --version"], cwd=self.repo, env={**self.env, "FAIL_AUTH": "1"}, text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")

    def test_git_credentials_use_gh_override(self):
        for alias, user in (("alt-github.com", "alt-user"), ("personal-github.com", "PeterCardenas")):
            for host in ("github.com", "gist.github.com"):
                with self.subTest(alias=alias, host=host):
                    self.select_remote(alias)
                    result = subprocess.run(["git", "credential", "fill"], input=f"protocol=https\nhost={host}\n\n", cwd=self.repo, env=self.env, text=True, capture_output=True, timeout=10)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertTrue(f"password=token-{user}\n" in result.stdout, "Credential helper did not use the repository-selected test token")

    def agent_shell(self, command, cwd=None, **env):
        agent_env = {key: value for key, value in self.env.items() if key not in ("GH_TOKEN", "GITHUB_TOKEN")}
        agent_env["PATH"] = f"{self.agent_bin}:{agent_env['PATH']}"
        result = subprocess.run(["bash", "-c", command], cwd=cwd or self.repo, env={**agent_env, **env}, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.split()

    def test_agent_gh_selects_account_for_every_call(self):
        self.select_remote("personal-github.com")
        outside = self.home / "outside"
        outside.mkdir()
        cases = (
            ("gh pr view", ["token=token-PeterCardenas"]),
            ("git status >/dev/null; gh pr view", ["token=token-PeterCardenas"]),
            ("for i in 1 2; do gh pr view; done", ["token=token-PeterCardenas"] * 2),
            ("echo $(gh pr view)", ["token=token-PeterCardenas"]),
            ("gh pr view -R AltOrg/monorepo", ["token=token-alt-user"]),
            ("gh pr view --repo=AltOrg/x", ["token=token-alt-user"]),
            ("gh api repos/AltOrg/x/pulls", ["token=token-alt-user"]),
            ("gh pr view https://github.com/AltOrg/x/pull/1", ["token=token-alt-user"]),
            ("gh repo view AltOrg/x", ["token=token-alt-user"]),
            ("gh pr view -R pwntester/octo.nvim", ["token=token-PeterCardenas"]),
            ("gh auth status", ["token=active"]),
            ("GH_TOKEN=mine gh pr view -R AltOrg/x", ["token=mine"]),
            (f"cd {outside}; gh pr view", ["token=active"]),
            (f"cd {outside}; gh pr view -R AltOrg/x", ["token=token-alt-user"]),
        )
        for command, expected in cases:
            with self.subTest(command=command):
                self.assertEqual(self.agent_shell(command), expected)

    def test_agent_gh_follows_cd_into_another_repo(self):
        work = self.home / "work"
        subprocess.run(["git", "init", "-q", str(work)], env=self.env, check=True)
        subprocess.run(["git", "-C", str(work), "config", "remote.origin.url", "alt-github.com:o/r"], env=self.env, check=True)
        self.select_remote("personal-github.com")
        self.assertEqual(self.agent_shell(f"gh pr view; cd {work}; gh pr view"), ["token=token-PeterCardenas", "token=token-alt-user"])

    def test_agent_gh_fails_instead_of_using_wrong_account(self):
        self.select_remote("alt-github.com")
        result = subprocess.run(["bash", "-c", "gh pr view"], cwd=self.repo, env={**self.env, "PATH": f"{self.agent_bin}:{self.env['PATH']}", "GH_TOKEN": "", "FAIL_AUTH": "1"}, text=True, capture_output=True)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")

    def test_fish_gh_uses_repo_flag_and_command_gh_stays_real(self):
        outside = self.home / "outside"
        outside.mkdir()
        fish = f"set fish_function_path {FUNCTIONS} $fish_function_path; gh pr view -R AltOrg/x; command gh pr view"
        result = subprocess.run(["fish", "--no-config", "-c", fish], cwd=outside, env=self.env, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.split(), ["token=token-alt-user", "token=unselected-test-token"])

    def test_claude_session_start_puts_agent_bin_first(self):
        settings = (ROOT / ".chezmoitemplates/claude-settings.json").read_text()
        command = re.search(r'"command": ("echo [^\n]*CLAUDE_ENV_FILE[^\n]*"),', settings).group(1)
        env_file = self.home / "claude-env"
        subprocess.run(["bash", "-c", json.loads(command)], env={**self.env, "CLAUDE_ENV_FILE": str(env_file)}, check=True)
        result = subprocess.run(["bash", "-c", f". {env_file}; command -v gh"], env=self.env, text=True, capture_output=True)
        self.assertEqual(result.stdout.strip(), f"{self.home}/.local/share/agent-bin/gh")


if __name__ == "__main__":
    unittest.main()
