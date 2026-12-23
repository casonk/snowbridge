"""The setup-volume recovery, run as a rewritten copy with fake mount tools only.

The copy points at a temporary fstab, mount point and device directory, and drops
the root check. Its PATH holds only the stand-ins below, so no real mount, umount,
e2fsck or cryptsetup can be reached.
"""

from __future__ import annotations

import shutil
import subprocess
import textwrap
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "recover_setup_share.sh"
TOOLS = ("awk", "cat", "ln", "mkdir", "rm", "rmdir", "stat", "touch")

pytestmark = pytest.mark.skipif(
    not all(shutil.which(tool) for tool in ("bash", *TOOLS)), reason="needs a POSIX userland"
)


class Host:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.bin = root / "bin"
        self.volume = root / "setup"
        self.share = root / "share"
        self.fstab = root / "fstab"
        self.log = root / "calls.log"
        devices = root / "by-uuid"
        for folder in (self.bin, self.volume, self.share, devices):
            folder.mkdir()
        self.fstab.write_text("")

        for tool in TOOLS:
            (self.bin / tool).symlink_to(shutil.which(tool))

        text = SCRIPT.read_text()
        for old, new in (
            ("/etc/fstab", str(self.fstab)),
            ("/dev/disk/by-uuid", str(devices)),
            ("MOUNT_POINT=/mnt/setup\n", f"MOUNT_POINT={self.volume}\n"),
            ('"${EUID:-$(id -u)}" -ne 0', "0 -ne 0"),
        ):
            assert old in text, f"recover_setup_share.sh no longer contains {old!r}"
            text = text.replace(old, new)
        self.script = root / "recover.sh"
        self.script.write_text(text)
        fs_uuid = next(line for line in text.splitlines() if line.startswith("FS_UUID="))
        (devices / fs_uuid.split("=", 1)[1].split()[0]).touch()

        self.stub("e2fsck", f"echo e2fsck >>'{self.log}'\n")
        self.stub("cryptsetup", "exit 1\n")
        self.stub("mountpoint", 'shift; [ -L "$1" ]\n')
        self.stub("umount", f'echo "umount $*" >>\'{self.log}\'\n')
        # A bind becomes a symlink to its source, so both report the same identity.
        self.stub(
            "mount",
            f"""
            echo "mount $*" >>'{self.log}'
            [ "$1" = -t ] && exit 0
            [ -e '{root}/bind-does-nothing' ] && exit 0
            source="$(awk -v t="$1" '$2 == t {{ print $1; exit }}' '{self.fstab}')"
            rmdir "$1"
            ln -s "$source" "$1"
            """,
        )

    def stub(self, name: str, body: str) -> None:
        path = self.bin / name
        path.write_text(f"#!{shutil.which('bash')}\nset -eu\n" + textwrap.dedent(body))
        path.chmod(0o755)

    def folder(self, name: str) -> tuple[Path, Path]:
        source, target = self.volume / name, self.share / name
        source.mkdir()
        target.mkdir()
        return source, target

    def run(self) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [shutil.which("bash"), str(self.script)],
            env={"PATH": str(self.bin)},
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )

    def calls(self) -> str:
        return self.log.read_text() if self.log.exists() else ""


@pytest.fixture
def host(tmp_path):
    return Host(tmp_path)


def test_binds_every_share_folder(host):
    lines = []
    for name in ("intake", "receipt"):
        source, target = host.folder(name)
        lines.append(f"{source} {target} none bind,x-systemd.requires-mounts-for=x 0 0")
    host.fstab.write_text("# comment\n\n" + "\n".join(lines) + "\n")

    result = host.run()

    assert result.returncode == 0, result.stderr
    assert "is read-write" in result.stdout
    for name in ("intake", "receipt"):
        assert (host.share / name).resolve() == host.volume / name


@pytest.mark.parametrize(
    "fstab",
    [
        "",
        "# {volume}/intake {share}/intake none bind 0 0\n",
        "/elsewhere/intake {share}/intake none bind 0 0\n",
        "garbage\n",
    ],
    ids=["empty", "commented-out", "other-volume", "unparsable"],
)
def test_no_share_folders_fails_before_touching_anything(host, fstab):
    host.fstab.write_text(fstab.format(volume=host.volume, share=host.share))

    result = host.run()

    assert result.returncode != 0
    assert "no bind mounts" in result.stderr
    assert "is read-write" not in result.stdout
    assert host.calls() == ""


@pytest.mark.parametrize(
    "bad",
    [
        "{volume}/receipt",
        "{volume}/receipt {share}/receipt",
        "{volume}/receipt relative/receipt none bind 0 0",
        "{volume}/receipt {share}/receipt none defaults 0 0",
    ],
    ids=["source-only", "no-options", "relative-target", "not-a-bind"],
)
def test_malformed_entry_fails_before_touching_anything(host, bad):
    source, target = host.folder("intake")
    host.fstab.write_text(
        f"{source} {target} none bind 0 0\n"
        + bad.format(volume=host.volume, share=host.share)
        + "\n"
    )

    result = host.run()

    assert result.returncode != 0
    assert "malformed" in result.stderr
    assert host.calls() == ""


def test_folder_left_unbound_after_remount_fails(host):
    source, target = host.folder("intake")
    host.fstab.write_text(f"{source} {target} none bind 0 0\n")
    (host.root / "bind-does-nothing").touch()

    result = host.run()

    assert result.returncode != 0
    assert str(target) in result.stderr
    assert "is read-write" not in result.stdout
