#!/bin/bash
# User-invoked update of an already signed DAS6035 installation.
# The source checkout and certificate fingerprint are local, never committed.
set -euo pipefail
umask 077
root="$HOME/Library/Application Support/Dahri"
app="$HOME/Applications/Dahri.app"
id=com.das6035.dahri
pin_file="$root/Signing/$id.identity"
fail() { printf '%s\n' "$*" >&2; exit 1; }
[[ $# == 0 && $EUID != 0 ]] || fail '사용자 계정에서 dahri-update를 실행하세요.'
[[ -r "$pin_file" ]] || fail '따리에 등록한 서명 인증서가 없습니다. 업데이트를 중단합니다.'
exec 9>"$root/Signing/$id.update.lock"
/usr/bin/lockf -s -t 0 9 || fail '이미 따리 업데이트가 진행 중입니다.'
pin=$(cat "$pin_file")
[[ "$pin" =~ ^[A-F0-9]{40}$ ]] || fail '서명 인증서 지문을 확인하세요.'
security find-identity -v -p codesigning | awk -v pin="$pin" '$2==pin {ok=1} END {exit !ok}' ||
    fail '키체인에 유효한 따리 인증서가 없습니다. 기존 앱을 유지합니다.'
repo=$(cat "$root/Signing/$id.source")
cd "$repo"
case "$(git remote get-url origin)" in
    git@github.com:itsme-junyoung/Dahri-DAS6035.git|https://github.com/itsme-junyoung/Dahri-DAS6035.git) ;;
    *) fail '따리의 원본 저장소를 확인할 수 없습니다.' ;;
esac
git fetch origin refs/heads/main:refs/remotes/origin/main
sha=$(git rev-parse --verify 'refs/remotes/origin/main^{commit}')
tag="$(date +%Y%m%d-%H%M%S)-main-${sha:0:7}"
rt="$root/Runtime-$tag"
bak="$root/Backups/Before-$tag"
mkdir -p "$root/Backups"
mkdir "$bak"
check_identity() {
    local bundle="$1" target leaf
    [[ "$(plutil -extract CFBundleIdentifier raw "$bundle/Contents/Info.plist")" == "$id" ]] ||
        fail '앱 식별자가 다릅니다.'
    codesign --verify --deep --strict "$bundle"
    for target in "$bundle" "$bundle/Contents/Helpers/DahriHelperCLI"; do
        leaf=$(mktemp -d "$bak/.cert.XXXXXXXX")
        codesign -d --extract-certificates="$leaf/cert-" "$target" 2>/dev/null
        [[ "$(shasum -a 1 "$leaf/cert-0" | awk '{print toupper($1)}')" == "$pin" ]] ||
            fail '설치된 앱과 서명 인증서가 다릅니다. 업데이트를 중단합니다.'
        rm -f "$leaf"/cert-*
        rmdir "$leaf"
    done
}
check_identity "$app"
old=$(plutil -extract DahriWorkspaceRoot raw "$app/Contents/Info.plist")
[[ "$old" == /* && "$old" != / ]] || fail '기존 앱의 실행 폴더를 확인할 수 없습니다.'
printf '%s\n' "$old" >"$bak/previous-runtime.txt"
mkdir "$rt"
trap 'rm -rf "$rt"' EXIT
echo "빌드 기록 $bak/build.log"
printf '%s\n' "$sha" > "$rt/.dahri-revision"
git archive "$sha" packages/dahri-core packages/dahri-ui packages/dahri-mac-helper .python-version LICENSE README.md THIRD_PARTY_NOTICES.md pyproject.toml uv.lock | tar -x -C "$rt"
cd "$rt"
printf '따리 %s 빌드 중\n' "${sha:0:7}"
(
    set -e
    uv sync --frozen --no-dev
    pnpm --dir packages/dahri-ui install --frozen-lockfile --prefer-offline
    ./packages/dahri-mac-helper/scripts/build-app.sh --identity "$pin"
) >"$bak/build.log" 2>&1
new="$rt/dist/Dahri.app"
check_identity "$new"
[[ "$(plutil -extract DahriWorkspaceRoot raw "$new/Contents/Info.plist")" == "$rt" ]]
[[ -x "$rt/.venv/bin/dahri" && -s "$rt/packages/dahri-ui/dist/index.html" ]]
dr=$(codesign -d -r- "$app" 2>/dev/null)
[[ -n "$dr" && "$(codesign -d -r- "$new" 2>/dev/null)" == "$dr" ]] ||
    fail 'macOS 앱 식별 조건이 달라져 설치를 중단합니다.'
# Only temporary compiler products inside the fresh runtime.
rm -rf "$rt/packages/dahri-mac-helper/.build" "$rt/packages/dahri-ui/node_modules"
# An instant cleanup can be active only in memory. Never terminate the app
# from the updater. Wait for a user-initiated quit and for the daemon to exit.
running() {
    local processes
    processes=$(ps -axww -o comm=) || return 0
    awk -v app="$app/Contents/" -v old="$old/.venv/" -v new="$rt/.venv/" '
        index($0, app)==1 || index($0, old)==1 || index($0, new)==1 {live=1}
        END {exit !live}
    ' <<<"$processes"
}

# Only the daemon launched by this bundle and runtime may attest to access.
# No TCC queries, proxy, redirects, or session tokens in process arguments.
probe() {
    python3 - "$1" "$app" "$2" "${3:-}" <<'PY'
import http.client
import json
import socket
import subprocess
import sys
import time
from pathlib import Path

mode, app, runtime, previous = sys.argv[1:]
path = Path.home() / ".dahri/run/session.json"


def get(port, token, route):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        conn.request("GET", "/api/v1/steward/" + route,
                     headers={"Authorization": "Bearer " + token})
        reply = conn.getresponse()
        if reply.status != 200:
            raise ValueError("unexpected response")
        return json.load(reply)
    finally:
        conn.close()


def process(pid):
    return subprocess.check_output(
        ["ps", "-ww", "-p", pid, "-o", "ppid=,comm="], text=True,
        stderr=subprocess.DEVNULL,
    ).strip().split(None, 1)


def check():
    session = json.loads(path.read_text()) if path.exists() else {}
    port = int(session.get("port", 47821))
    if mode == "idle":
        # Another checkout can be serving the same data directory.
        for candidate in {port, 47821}:
            try:
                with socket.create_connection(("127.0.0.1", candidate), timeout=1):
                    sys.exit("따리 서비스가 실행 중입니다. 종료 후 다시 실행하세요.")
            except ConnectionRefusedError:
                pass
        return session.get("created_at", "none")
    if mode == "after" and session["created_at"] == previous:
        return None
    listeners = subprocess.check_output(
        ["lsof", "-nP", "-a", f"-iTCP:{port}", "-sTCP:LISTEN", "-Fp"], text=True,
        stderr=subprocess.DEVNULL,
    )
    pid, = [line[1:] for line in listeners.splitlines() if line.startswith("p")]
    parent, executable = process(pid)
    if not executable.startswith(runtime + "/.venv/bin/"):
        return None
    if process(parent)[1] != app + "/Contents/MacOS/MenuBarLauncher":
        return None
    access = get(port, session["token"], "trash-access")
    if type(access) is bool:
        return "true" if access else "false"
    if access is None:
        cfg = get(port, session["token"], "settings")
        keys = ("enabled", "trash_sentinel_enabled", "trash_sentinel_watch_trash")
        if any(cfg[key] is False for key in keys):
            return "disabled"
        return "pending"
    return None


deadline = time.monotonic() + (20 if mode == "after" else 0)
while True:
    try:
        result = check()
    except (ValueError, TypeError, KeyError, OSError, subprocess.CalledProcessError,
            http.client.HTTPException):
        result = None
    if result not in (None, "pending") or time.monotonic() >= deadline:
        if mode == "idle" and not result:
            sys.exit("기존 따리의 종료를 확인할 수 없습니다.")
        print(result or "unknown")
        break
    time.sleep(0.5)
PY
}

before=unknown
if running; then
    before=$(probe before "$old")
    echo '진행 중인 정리가 끝나면 메뉴 막대에서 따리를 종료하세요. 종료 후 자동으로 이어집니다.'
    for i in {1..600}; do running || break; sleep .5; done
    if running; then fail '따리가 종료되지 않아 기존 앱을 유지합니다.'; fi
fi
probe idle "$old" >/dev/null
db="$HOME/.dahri/db/dahri.sqlite3"
if [[ -f "$db" ]]; then
    active=$(/usr/bin/sqlite3 -bail -cmd 'PRAGMA query_only=ON;' "$db" "SELECT EXISTS(SELECT 1 FROM steward_cleanup_runs WHERE status='running') OR EXISTS(SELECT 1 FROM action_batches WHERE status IN ('COMMITTING','UNDOING'));")
    [[ "$active" == 0 ]] || fail '진행 중인 정리 작업이 끝난 다음에 다시 실행하세요.'
    ditto "$HOME/.dahri/db" "$bak/db"
    [[ "$(/usr/bin/sqlite3 "$bak/db/dahri.sqlite3" 'PRAGMA quick_check;')" == ok ]]
fi
if [[ -f "$HOME/.dahri/config.toml" ]]; then cp -p "$HOME/.dahri/config.toml" "$bak/"; fi
if [[ -f "$HOME/Library/Preferences/$id.plist" ]]; then defaults export "$id" "$bak/preferences.plist"; fi
if running; then fail '따리가 다시 실행되어 기존 앱을 유지합니다.'; fi
previous=$(probe idle "$old")
restore_on_error() {
    [[ -d "$bak/Dahri.previous-bundle" ]] || return 0
    if running || ! probe idle "$old" >/dev/null; then
        printf '실행 상태를 확인할 수 없어 앱을 유지합니다. 따리를 종료한 뒤 이전 앱 백업을 확인하세요. %s\n' "$bak" >&2
        return 0
    fi
    if [[ -d "$app" ]]; then mv "$app" "$bak/failed-build"; fi
    mv "$bak/Dahri.previous-bundle" "$app"
    echo '이전 앱을 복원했습니다.' >&2
    open "$app" || true
}
trap restore_on_error EXIT
mv "$app" "$bak/Dahri.previous-bundle"
mv "$new" "$app"
open "$app"
after=$(probe after "$rt" "$previous")
[[ "$after" != unknown ]] || fail '설치 후 새 앱의 실행을 확인하지 못했습니다.'
trap - EXIT
printf '기존 앱과 설정 백업 %s\n' "$bak"
case "$after" in
    true) echo '휴지통 접근 가능' ;;
    disabled) echo '휴지통 감시가 꺼져 있어 접근 확인을 건너뛰었습니다.' ;;
    pending) fail '새 앱이 실행됐지만 휴지통 접근 확인은 보류됐습니다. 내 Mac 관리에서 다시 확인하세요.' ;;
    false) fail '새 앱이 실행됐지만 휴지통 접근이 허용되지 않았습니다. 내 Mac 관리에서 확인하세요.' ;;
    *) fail '새 앱의 휴지통 접근 결과를 해석할 수 없습니다.' ;;
esac
if [[ "$before" == true && "$after" != true ]]; then
    fail '설치 전의 휴지통 접근을 확인하지 못했습니다. 내 Mac 관리에서 확인하세요.'
fi
printf '따리 %s 설치 완료\n' "${sha:0:7}"
