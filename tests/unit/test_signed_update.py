"""Run the macOS updater with a private HOME, fake app processes and no network."""

import hashlib
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "packages/dahri-mac-helper/scripts"
SIGN = SCRIPTS / "sign-persistent.sh"
UPDATE = SCRIPTS / "update-signed-app.sh"
APP = Path("Applications/Dahri.app")
ROOT = Path("Library/Application Support/Dahri")
PIN = ROOT / "Signing/com.das6035.dahri.identity"
CERT = hashlib.sha1(b"fixture").hexdigest().upper()
pytestmark = pytest.mark.skipif(sys.platform != "darwin" or os.geteuid() == 0, reason="macOS user")

# Dispatch in place of build, macOS and process tools. Never open an actual bundle.
TOOLS = r"""#!/bin/bash
set -eu
case "${0##*/}" in
    security) echo "1) $CERT" ;;
    codesign)
        case "$2" in
            --extract-certificates=*)
                printf fixture > "${2#*=}0"
                if [[ "$CASE" == mismatch && "$3" == */dist/*/Contents/Helpers/* ]]; then
                    printf other > "${2#*=}0"
                fi ;;
            -r-) echo 'designated => fixture' ;;
            --sign) echo "$3" > "$HOME/signed" ;;
        esac ;;
    git)
        case "$1" in
            remote) echo https://github.com/itsme-junyoung/Dahri-DAS6035.git ;;
            rev-parse) echo 1234567 ;;
            archive) tar -cf - -C "$HOME/source" . ;;
        esac ;;
    plutil)
        if [[ "$2" == CFBundleIdentifier ]]; then echo com.das6035.dahri
        elif [[ "$4" == */dist/* ]]; then echo "$PWD"
        else echo "$HOME/old"; fi ;;
    ps)
        if [[ "$1" == -axww ]]; then
            if [[ "$CASE" == running && ! -e "$HOME/quit" ]]; then
                echo "$HOME/Applications/Dahri.app/Contents/MacOS/MenuBarLauncher"
                touch "$HOME/quit"
            fi
        elif [[ "$3" == 100 ]]; then
            if [[ "$CASE" == foreign ]]; then echo '200 /other/.venv/bin/python'
            elif [[ -e "$HOME/opened" ]]; then echo "200 $PWD/.venv/bin/python"
            else echo "200 $HOME/old/.venv/bin/python"; fi
        else echo "1 $HOME/Applications/Dahri.app/Contents/MacOS/MenuBarLauncher"; fi ;;
    lsof) echo p100 ;;
    open)
        if [[ -e "$1/new" ]]; then
            touch "$HOME/opened"
            if [[ "$CASE" == no-launch ]]; then exit 1; fi
            if [[ "$CASE" != stale ]]; then
                echo '{"created_at":"new","port":47821,"token":"fixture"}' > "$HOME/.dahri/run/session.json"
            fi
        fi ;;
    swift) touch "$HOME/terminated"; exit 1 ;;
    uv|pnpm) ;;
    *) exit 1 ;;
esac
"""

# Simulate loopback HTTP and fast-forward only the retry clock.
PROBES = """
import http.client, io, itertools, os, socket, time
from pathlib import Path
case = os.environ["CASE"]
home = Path.home()
time.monotonic = itertools.count(0, 11).__next__

def connect(*args, **kwargs):
    if case == "busy":
        return socket.socket()
    raise ConnectionRefusedError()

class Connection:
    def __init__(self, host, port, timeout):
        assert host == "127.0.0.1"
    def request(self, method, url, headers):
        assert method == "GET" and headers["Authorization"] == "Bearer fixture"
        self.url = url
    def getresponse(self):
        if self.url.endswith("/settings"):
            data = b'{"enabled":true,"trash_sentinel_enabled":true,"trash_sentinel_watch_trash":' + (b'false}' if case == "off" else b'true}')
        else:
            assert self.url.endswith("/trash-access")
            with (home / "checks").open("a") as stream:
                stream.write("x")
            data = {"off": b"null", "pending": b"null", "denied": b"false"}.get(case, b"true")
        reply = io.BytesIO(data)
        reply.status = 200
        return reply
    def close(self):
        pass

socket.create_connection = connect
http.client.HTTPConnection = Connection
"""


@pytest.fixture
def run_script(tmp_path):
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "sitecustomize.py").write_text(PROBES)
    (tools / "python3").symlink_to(sys.executable)
    for name in [
        "security",
        "codesign",
        "git",
        "plutil",
        "ps",
        "lsof",
        "open",
        "swift",
        "uv",
        "pnpm",
    ]:
        tool = tools / name
        tool.write_text(TOOLS)
        tool.chmod(0o700)
    build = tmp_path / "source/packages/dahri-mac-helper/scripts/build-app.sh"
    build.parent.mkdir(parents=True)
    build.write_text(
        """#!/bin/bash
set -eu
[[ "$1" == --identity && "$2" == "$CERT" ]]
mkdir -p dist/Dahri.app .venv/bin packages/dahri-ui/dist
touch dist/Dahri.app/new .venv/bin/dahri
chmod +x .venv/bin/dahri
echo ui > packages/dahri-ui/dist/index.html
"""
    )
    build.chmod(0o700)
    (tmp_path / APP).mkdir(parents=True)
    (tmp_path / APP / "old").touch()
    pin = tmp_path / PIN
    pin.parent.mkdir(parents=True)
    pin.write_text(CERT)
    pin.with_suffix(".source").write_text(str(tmp_path))
    session = tmp_path / ".dahri/run/session.json"
    session.parent.mkdir(parents=True)
    session.write_text('{"created_at":"old","port":47821,"token":"fixture"}')

    def run(case, script=UPDATE):
        args = ["--target", str(tmp_path / APP)] if script == SIGN else []
        return subprocess.run(
            ["/bin/bash", str(script), *args],
            env=dict(
                HOME=str(tmp_path),
                PATH=f"{tools}:/usr/bin:/bin",
                PYTHONPATH=str(tools),
                CERT=CERT,
                CASE=case,
            ),
            cwd=tmp_path,
            capture_output=True,
            text=True,
            timeout=15,
        )

    return run


@pytest.mark.parametrize("value", ["invalid", "A" * 40, None])
def test_invalid_or_missing_identity_never_falls_back(tmp_path, run_script, value):
    pin = tmp_path / PIN
    if value is None:
        pin.unlink()
    else:
        pin.write_text(value)
    for script in (SIGN, UPDATE):
        assert run_script("invalid", script).returncode != 0
    assert not (tmp_path / "signed").exists()
    assert (tmp_path / APP / "old").exists()


def test_pinned_build_and_update_wait_for_quit(tmp_path, run_script):
    assert run_script("running", SIGN).returncode == 0
    assert (tmp_path / "signed").read_text().strip() == CERT
    result = run_script("running")
    assert result.returncode == 0, result.stderr
    assert "종료 후 자동" in result.stdout and "휴지통 접근 가능" in result.stdout
    assert (tmp_path / "checks").read_text() == "xx"
    assert not (tmp_path / "terminated").exists()
    assert (tmp_path / APP / "new").exists()
    assert list((tmp_path / ROOT).glob("Backups/*/Dahri.previous-bundle/old"))


@pytest.mark.parametrize("case", ["mismatch", "busy", "stale", "foreign", "no-launch"])
def test_update_preserves_or_restores_old_app(tmp_path, run_script, case):
    result = run_script(case)
    assert result.returncode != 0 and "설치 완료" not in result.stdout
    assert (tmp_path / APP / "old").exists()
    assert not (tmp_path / "checks").exists()
    assert (tmp_path / "opened").exists() == (case in {"stale", "foreign", "no-launch"})


@pytest.mark.parametrize(
    ("case", "status", "message", "checks"),
    [("off", 0, "건너뛰었습니다", 1), ("pending", 1, "보류", 2), ("denied", 1, "허용되지", 1)],
)
def test_access_result_is_explicit(tmp_path, run_script, case, status, message, checks):
    result = run_script(case)
    assert result.returncode == status, result.stderr
    assert message in result.stdout + result.stderr
    assert ("설치 완료" in result.stdout) == (status == 0)
    assert (tmp_path / "checks").read_text() == "x" * checks
    assert (tmp_path / APP / "new").exists()
