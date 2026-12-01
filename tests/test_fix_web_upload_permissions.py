"""The web-upload permission fix, run end to end with stand-ins for the cluster and the web service."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import textwrap
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "fix_web_upload_permissions.sh"
# The script insists on root; a user namespace provides it without any real privilege.
AS_ROOT = ["unshare", "--user", "--map-root-user"]


def _can_run() -> bool:
    if not all(shutil.which(tool) for tool in ("unshare", "setfacl", "getfacl", "flock")):
        return False
    return subprocess.run([*AS_ROOT, "true"], capture_output=True, check=False).returncode == 0


pytestmark = pytest.mark.skipif(not _can_run(), reason="needs user namespaces and ACL tools")


def _stub(path: Path, body: str) -> None:
    path.write_text("#!/usr/bin/env bash\nset -eu\n" + textwrap.dedent(body))
    path.chmod(0o755)


@pytest.fixture
def host(tmp_path):
    """A dev folder, a database held open by a "service", and fake kubectl, setpriv and curl."""
    dev, db, bin_ = tmp_path / "dev", tmp_path / "db", tmp_path / "bin"
    for folder in (dev, db, bin_):
        folder.mkdir()
    (dev / "old").mkdir(mode=0o750)
    (db / "filebrowser.db").write_text("database")
    log = tmp_path / "calls.log"
    _stub(
        bin_ / "kubectl",
        f"""
        echo "kubectl $*" >>'{log}'
        case "$*" in
          *"get deployment"*) printf 1 ;;
          *--replicas=0*) [ -e '{tmp_path}/stuck' ] || touch '{tmp_path}/stop' ;;
        esac
        """,
    )
    _stub(bin_ / "setpriv", 'while [ "$1" != -- ]; do shift; done; shift; exec "$@"\n')
    _stub(
        bin_ / "filebrowser",
        f"""
        echo "filebrowser $*" >>'{log}'
        [ "$2" = cat ] && echo "  Directory Creation Mode:               0o770"
        exit 0
        """,
    )
    _stub(
        bin_ / "curl",
        f"""
        case "$*" in
          *api/login*) printf a.b.c ;;
          *"-X DELETE"*) rmdir '{dev}'/zz-permission-check-* ;;
          *api/resources/dev/*) url="${{!#}}"; name="${{url%/?override=false}}"
            mkdir -m 0770 "{dev}/${{name##*/}}" ;;
        esac
        """,
    )
    # The "service" holds the database lock until kubectl scales it down.
    service = subprocess.Popen(
        [
            "flock",
            str(db / "filebrowser.db"),
            "bash",
            "-c",
            f"touch '{tmp_path}/held'; until [ -e '{tmp_path}/stop' ]; do sleep 0.1; done",
        ]
    )
    for _ in range(200):
        if (tmp_path / "held").exists():
            break
        subprocess.run(["sleep", "0.05"], check=True)
    command = [
        *AS_ROOT,
        "bash",
        str(SCRIPT),
        "--dev-dir",
        str(dev),
        "--db-dir",
        str(db),
        "--binary",
        str(bin_ / "filebrowser"),
        "--backup-dir",
        str(tmp_path / "backups"),
    ]
    env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}"}
    yield {"tmp": tmp_path, "dev": dev, "command": command, "env": env, "log": log}
    (tmp_path / "stop").touch()
    service.wait(timeout=20)


def run(host, *extra):
    return subprocess.run(
        [*host["command"], *extra],
        env=host["env"],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def test_fix_stops_the_service_applies_both_changes_and_verifies(host):
    done = run(host)

    assert done.returncode == 0, done.stderr
    assert "done: web-uploaded folders are now mode" in done.stdout
    calls = host["log"].read_text()
    assert calls.index("--replicas=0") < calls.index("--dirMode 0770") < calls.index("--replicas=1")
    assert "wait --for=delete" not in calls
    assert stat.S_IMODE((host["dev"] / "old").stat().st_mode) & 0o070 == 0o070
    acl = subprocess.run(
        ["getfacl", "-p", str(host["dev"] / "old")], capture_output=True, text=True, check=True
    ).stdout
    assert "default:group::rwx" in acl
    assert len(list((host["tmp"] / "backups").iterdir())) == 2


def test_a_database_that_stays_locked_changes_nothing_and_restarts_the_service(host):
    (host["tmp"] / "stuck").touch()

    done = run(host, "--stop-timeout", "2")

    assert done.returncode == 1
    assert "still in use" in done.stderr
    calls = host["log"].read_text()
    assert "--dirMode" not in calls and "--replicas=1" in calls
    assert stat.S_IMODE((host["dev"] / "old").stat().st_mode) == 0o750


def test_dry_run_changes_nothing(host):
    done = run(host, "--dry-run")

    assert done.returncode == 0 and "nothing changed" in done.stdout
    assert "scale" not in host["log"].read_text()
