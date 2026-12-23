from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_filebrowser_backend.sh"

FAKE_CURL = """#!/usr/bin/env bash
# Healthy File Browser response: write headers to --dump-header, print 200.
while [[ $# -gt 0 ]]; do
  case "$1" in
    --dump-header) printf 'HTTP/1.1 200 OK\\r\\nContent-Type: text/html; charset=utf-8\\r\\n' > "$2"; shift 2 ;;
    --output) : > "$2"; shift 2 ;;
    --max-time|--write-out) shift 2 ;;
    *) shift ;;
  esac
done
printf '200'
"""


class CheckFileBrowserBackendTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self._write_tool("curl", FAKE_CURL)

    def _write_tool(self, name: str, body: str) -> None:
        path = self.bin / name
        path.write_text(body, encoding="utf-8")
        path.chmod(0o755)

    def _fake_podman(self, running: str, conmon_pid: int) -> None:
        self._write_tool(
            "podman",
            f"#!/usr/bin/env bash\n[[ $1 == inspect ]] && echo '{running} {conmon_pid}'\n",
        )

    def _live_conmon(self) -> int:
        # A process whose comm is "conmon", standing in for Podman's monitor.
        binary = self.tmp / "conmon"
        shutil.copy(shutil.which("sleep"), binary)
        proc = subprocess.Popen([str(binary), "30"])
        self.addCleanup(proc.wait)
        self.addCleanup(proc.kill)
        for _ in range(50):
            if Path(f"/proc/{proc.pid}/comm").read_text().strip() == "conmon":
                break
            time.sleep(0.01)
        return proc.pid

    def _run(self, *args: str, **extra_env: str) -> subprocess.CompletedProcess[str]:
        env = {
            **os.environ,
            "PATH": f"{self.bin}:/usr/bin:/bin",
            # Keep this machine's deploy-mode marker out of the test.
            "SNOWBRIDGE_FILES_STATE_DIR": str(self.tmp),
            **extra_env,
        }
        return subprocess.run(
            ["bash", str(SCRIPT), "--url", "http://127.0.0.1:8080/", *args],
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )

    @unittest.skipUnless(Path("/proc/self/comm").exists(), "needs procfs")
    def test_healthy_backend_with_live_conmon_passes(self) -> None:
        self._fake_podman("true", self._live_conmon())

        result = self._run()

        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertNotIn("without conmon", result.stdout + result.stderr)

    def test_running_container_without_conmon_is_unhealthy(self) -> None:
        self._fake_podman("true", 0)

        result = self._run()

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("running without conmon (pid 0)", result.stdout + result.stderr)

    def test_conmon_pid_that_is_another_process_is_unhealthy(self) -> None:
        self._fake_podman("true", os.getpid())

        result = self._run()

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("running without conmon", result.stdout + result.stderr)

    def test_unknown_container_state_does_not_fail_healthy_probe(self) -> None:
        self._write_tool("podman", "#!/usr/bin/env bash\nexit 125\n")

        result = self._run()

        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)

    def _k3s_marker(self) -> dict[str, str]:
        state = self.tmp / "state"
        state.mkdir()
        (state / "deploy-mode").write_text("k3s\n", encoding="utf-8")
        # Never read this machine's real share layout (and so never reach a real cluster).
        return {
            "SNOWBRIDGE_FILES_STATE_DIR": str(state),
            "SNOWBRIDGE_FILES_LAYOUT": str(self.tmp / "folders.ini"),
        }

    def _k3s_pod(self, *, stale: bool, fixed_by_restart: bool = True) -> tuple[dict[str, str], Path]:
        """A share with one folder and a fake kubectl whose pod does or does not see it."""
        source = self.tmp / "source"
        source.mkdir()
        (self.tmp / "folders.ini").write_text(
            f"[global]\nshare_root = {self.tmp}/share\n[folder Documents]\nsource = {source}\n",
            encoding="utf-8",
        )
        info = source.stat()
        good = f"{info.st_dev}:{info.st_ino}"
        seen = self.tmp / "seen"
        seen.write_text("1:1\n" if stale else f"{good}\n", encoding="utf-8")
        calls = self.tmp / "kubectl.log"
        after = good if fixed_by_restart else "1:1"
        self._write_tool(
            "kubectl",
            "#!/usr/bin/env bash\n"
            f'echo "$*" >> "{calls}"\n'
            'case "$*" in\n'
            f'  *" exec "*) cat "{seen}" ;;\n'
            f'  *"rollout restart"*) echo "{after}" > "{seen}" ;;\n'
            "esac\n",
        )
        return self._k3s_marker(), calls

    def test_k3s_mode_restarts_a_pod_that_does_not_see_the_mounted_folder(self) -> None:
        env, calls = self._k3s_pod(stale=True)

        result = self._run("--restart", **env)

        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("rollout restart deployment/snowbridge-files-web", calls.read_text())
        self.assertIn("/srv/Documents", calls.read_text())

    def test_k3s_mode_leaves_a_pod_with_current_folders_alone(self) -> None:
        env, calls = self._k3s_pod(stale=False)

        result = self._run("--restart", **env)

        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertNotIn("rollout", calls.read_text())

    def test_k3s_mode_fails_when_a_restart_does_not_refresh_the_folder(self) -> None:
        env, _calls = self._k3s_pod(stale=True, fixed_by_restart=False)

        result = self._run("--restart", **env)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("still does not see", result.stdout + result.stderr)

    def test_k3s_mode_without_restart_only_reports_a_stale_folder(self) -> None:
        env, calls = self._k3s_pod(stale=True)

        result = self._run(**env)

        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("rollout", calls.read_text())

    def test_k3s_mode_does_not_restart_while_a_source_folder_is_missing(self) -> None:
        env, calls = self._k3s_pod(stale=True)
        (self.tmp / "source").rmdir()

        result = self._run("--restart", **env)

        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("warning", result.stdout + result.stderr)
        self.assertFalse(calls.exists())

    def test_k3s_mode_warns_and_does_not_restart_when_the_pod_cannot_be_read(self) -> None:
        env, calls = self._k3s_pod(stale=True)
        self._write_tool("kubectl", f'#!/usr/bin/env bash\necho "$*" >> "{calls}"\nexit 1\n')

        result = self._run("--restart", **env)

        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("warning", result.stdout + result.stderr)
        self.assertNotIn("rollout", calls.read_text())

    def test_k3s_mode_never_recreates_the_host_container(self) -> None:
        # The pod holds the port and the host container is stopped on purpose: even with a
        # container that looks orphaned, the script must only probe, never run compose.
        self._fake_podman("true", 0)
        self._write_tool("podman-compose", "#!/usr/bin/env bash\necho compose-ran >&2\nexit 99\n")

        result = self._run(**self._k3s_marker())

        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("served by the K3s pod", result.stdout + result.stderr)
        self.assertNotIn("compose-ran", result.stdout + result.stderr)

    def test_k3s_mode_reports_an_unhealthy_pod_without_touching_compose(self) -> None:
        self._write_tool("curl", "#!/usr/bin/env bash\nprintf 000\nexit 7\n")
        self._write_tool("podman-compose", "#!/usr/bin/env bash\necho compose-ran >&2\nexit 99\n")

        result = self._run(**self._k3s_marker())

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("deploy/deploy.sh --mode k3s status", result.stdout + result.stderr)
        self.assertNotIn("compose-ran", result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
