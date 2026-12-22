import os
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).parent
WL_COPY = ROOT / "dot_local/bin/executable_wl-copy"

MAC_ADDRESS = "100.64.0.1"
PHONE_ADDRESS = "100.64.0.3"


class WlCopyTest(unittest.TestCase):
    def run_wl_copy(
        self, args: list[str], client_address: str = MAC_ADDRESS, exit_code: int = 0
    ) -> tuple[subprocess.CompletedProcess[bytes], str]:
        """Run the wrapper against a fake ssh, returning the ssh argv it used."""
        with tempfile.TemporaryDirectory() as temp_dir:
            bin_dir = Path(temp_dir)
            log = bin_dir / "log"
            log.touch()
            ssh = bin_dir / "ssh"
            ssh.write_text(
                "#!/bin/sh\n"
                f'if [ "$1" = -G ]; then echo "hostname {MAC_ADDRESS}"; exit 0; fi\n'
                f"printf '%s\\n' \"$@\" > '{log}'\ncat >> '{log}'\n"
                f"exit {exit_code}\n"
            )
            ssh.chmod(0o755)
            result = subprocess.run(
                ["python3", str(WL_COPY), *args],
                input=b"<b>hello</b>",
                env={
                    **os.environ,
                    "PATH": f"{bin_dir}:{os.environ['PATH']}",
                    "SSH_CONNECTION": f"{client_address} 53778 100.64.0.2 22",
                },
                capture_output=True,
                timeout=30,
                check=False,
            )
            return result, log.read_text()

    def test_html_copy_reaches_the_mac_with_a_connect_timeout(self):
        result, ssh_call = self.run_wl_copy(["--type", "text/html"])

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("osascript", ssh_call)
        self.assertIn("ConnectTimeout=", ssh_call)
        self.assertIn("BatchMode=yes", ssh_call)

    def test_text_copy_pipes_stdin_to_pbcopy(self):
        result, ssh_call = self.run_wl_copy([])

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("pbcopy\n<b>hello</b>", ssh_call)

    def test_unreachable_mac_reports_an_error(self):
        result, _ = self.run_wl_copy(["--type", "text/html"], exit_code=255)

        self.assertEqual(result.returncode, 1)
        self.assertIn(b"Cannot write the macOS clipboard", result.stderr)

    def test_another_tailnet_device_does_not_overwrite_the_mac_clipboard(self):
        result, ssh_call = self.run_wl_copy([], client_address=PHONE_ADDRESS)

        self.assertEqual(result.returncode, 1)
        self.assertEqual(ssh_call, "")
        self.assertIn(PHONE_ADDRESS.encode(), result.stderr)

    def test_non_tailnet_client_address_still_copies_to_the_mac(self):
        result, ssh_call = self.run_wl_copy([], client_address="::1")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("pbcopy", ssh_call)


if __name__ == "__main__":
    unittest.main()
