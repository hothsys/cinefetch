"""First-run behaviour of ./server.sh, with stubbed macOS commands and Pythons."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# A stand-in for python3. VERSION is what it reports; "-m venv" copies it, and,
# like the real module, never replaces an interpreter that is already there.
PYTHON = """#!/bin/bash
VERSION={version}
case "$1" in
  -c) case "$2" in
        *version_info*) echo "$VERSION" ;;
        *) [[ -f "$STATE/listening" ]] ;;
      esac ;;
  -m) mkdir -p "$3/bin"
      [[ -e "$3/bin/python" ]] || cp "$0" "$3/bin/python"
      printf '#!/bin/bash\\n%s\\n' 'echo . >> "$STATE/pips"; exit ${{PIP_STATUS:-0}}' > "$3/bin/pip"
      chmod +x "$3/bin/pip" ;;
  -u) echo "$VERSION" > "$STATE/ran"; touch "$STATE/listening"; exec sleep 2 ;;
esac
"""


class Box:
    def __init__(self, tmp: Path):
        self.app, self.bin, self.state = tmp / "app", tmp / "bin", tmp / "state"
        for d in (self.app, self.bin, self.state):
            d.mkdir()
        for name in ("server.sh", "app.conf", "requirements.txt"):
            shutil.copy(ROOT / name, self.app / name)
        self.stub("uname", "#!/bin/bash\necho Darwin\n")
        self.stub("open", "#!/bin/bash\n")
        self.stub("xdg-open", "#!/bin/bash\n")
        # Tools are present unless a test says otherwise.
        self.stub("xcode-select", "#!/bin/bash\nexit 0\n")
        self.stub("pgrep", "#!/bin/bash\nexit 1\n")

    def stub(self, name, body):
        path = self.bin / name
        path.write_text(body)
        path.chmod(0o755)

    def python(self, version):
        self.stub("python3", PYTHON.format(version=version))

    def start(self, **env):
        (self.state / "listening").unlink(missing_ok=True)
        (self.app / ".server.pid").unlink(missing_ok=True)
        env = {
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "STATE": str(self.state),
            "APPLE_PYTHON": str(self.bin / "python3"),
            "CLT_POLL_SECONDS": "0",
            **env,
        }
        return subprocess.run(
            ["bash", str(self.app / "server.sh"), "start"],
            env={**{"HOME": os.environ.get("HOME", "/tmp")}, **env},
            capture_output=True,
            text=True,
            timeout=30,
        )

    @property
    def ran(self):
        return (self.state / "ran").read_text().strip()


@pytest.fixture
def box(tmp_path):
    return Box(tmp_path)


def missing_tools(box, install="exit 0", appears_after=2):
    box.stub(
        "xcode-select",
        f"""#!/bin/bash
if [[ "$1" == --install ]]; then echo yes >> "$STATE/installs"; {install}; fi
echo . >> "$STATE/polls"
(( $(wc -l < "$STATE/polls") > {appears_after} ))
""",
    )


def test_installs_tools_waits_and_continues(box):
    box.python("3.12")
    missing_tools(box)
    result = box.start()
    assert result.returncode == 0, result.stderr
    assert "Command Line Tools installed." in result.stdout
    assert (box.state / "installs").exists()


def test_tools_done_but_python_still_old(box):
    box.python("3.9")
    missing_tools(box)
    result = box.start()
    assert result.returncode == 1
    assert "only Python remains" in result.stderr
    assert not (box.app / ".venv").exists()


def test_installer_that_cannot_start_exits(box):
    box.python("3.9")
    missing_tools(box, install="exit 1", appears_after=999)
    result = box.start()
    assert result.returncode == 1
    assert "did not start" in result.stderr


def test_cancelled_dialog_exits(box):
    box.python("3.9")
    missing_tools(box, appears_after=999)
    # Open on the first look, closed from then on.
    box.stub("pgrep", '#!/bin/bash\n[[ -f "$STATE/seen" ]] && exit 1\ntouch "$STATE/seen"\n')
    result = box.start()
    assert result.returncode == 1
    assert "closed before it finished" in result.stderr


def test_wait_is_bounded(box):
    box.python("3.9")
    missing_tools(box, appears_after=999)
    result = box.start(CLT_WAIT_SECONDS="0")
    assert result.returncode == 1
    assert "Gave up waiting" in result.stderr


@pytest.mark.parametrize("system", ["Linux", "Darwin"])
def test_own_python_never_sees_the_installer(box, system):
    box.python("3.12")
    box.stub("uname", f"#!/bin/bash\necho {system}\n")
    missing_tools(box, appears_after=999)
    # Not Apple's placeholder on a Mac; irrelevant on Linux.
    env = {"APPLE_PYTHON": "/nowhere"} if system == "Darwin" else {}
    result = box.start(**env)
    assert result.returncode == 0, result.stderr
    assert not (box.state / "installs").exists()


def test_failed_install_then_newer_python_rebuilds_venv(box):
    box.python("3.12")
    assert box.start(PIP_STATUS="1").returncode != 0
    box.python("3.13")
    result = box.start()
    assert result.returncode == 0, result.stderr
    assert box.ran == "3.13"


def test_old_venv_is_rebuilt(box):
    box.python("3.9")
    subprocess.run([str(box.bin / "python3"), "-m", "venv", str(box.app / ".venv")], check=True)
    (box.app / ".venv" / ".installed").touch()
    box.python("3.12")
    result = box.start()
    assert result.returncode == 0, result.stderr
    assert box.ran == "3.12"


def test_good_venv_survives_an_older_system_python(box):
    box.python("3.12")
    assert box.start().returncode == 0
    box.python("3.9")
    result = box.start()
    assert result.returncode == 0, result.stderr
    assert box.ran == "3.12"


def test_new_requirements_install_into_a_good_venv(box):
    box.python("3.12")
    assert box.start().returncode == 0
    box.python("3.9")
    later = (box.app / ".venv" / ".installed").stat().st_mtime + 10
    os.utime(box.app / "requirements.txt", (later, later))
    result = box.start()
    assert result.returncode == 0, result.stderr
    assert box.ran == "3.12"
    assert len((box.state / "pips").read_text().split()) == 2
