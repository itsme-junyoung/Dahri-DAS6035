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
mkdir "$rt"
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
db="$HOME/.dahri/db/dahri.sqlite3"
if [[ -f "$db" ]]; then
    active=$(/usr/bin/sqlite3 -bail -cmd 'PRAGMA query_only=ON;' "$db" "SELECT EXISTS(SELECT 1 FROM steward_cleanup_runs WHERE status='running') OR EXISTS(SELECT 1 FROM action_batches WHERE status IN ('COMMITTING','UNDOING'));")
    [[ "$active" == 0 ]] || fail '진행 중인 정리 작업이 끝난 다음에 다시 실행하세요.'
fi
# Read only the app's opt-in-gated check, never the TCC database or file contents.
trash_access() {
    python3 - "$1" <<'PY'
import json
import sys
import time
import urllib.request
from pathlib import Path

opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
for _ in range(int(sys.argv[1])):
    try:
        session = json.loads((Path.home()/".dahri/run/session.json").read_text())
        url = f"http://127.0.0.1:{int(session['port'])}/api/v1/steward/trash-access"
        request = urllib.request.Request(url, headers={"Authorization": "Bearer " + session["token"]})
        with opener.open(request, timeout=2) as response:
            print(json.dumps(json.load(response)))
        break
    except (ValueError, OSError, KeyError):
        time.sleep(0.5)
else:
    print("unknown")
PY
}
before=$(trash_access 1)
defaults export "$id" "$bak/preferences.plist"
plutil -extract DahriWorkspaceRoot raw "$app/Contents/Info.plist" >"$bak/previous-runtime.txt"
swift -e 'import AppKit
let path=NSHomeDirectory()+"/Applications/Dahri.app"
for app in NSRunningApplication.runningApplications(withBundleIdentifier: "com.das6035.dahri") {
    guard app.bundleURL?.path == path, app.terminate() else { exit(1) }
}'
running() { ps -axo comm= | awk -v app="$app/Contents/" -v old="$(cat "$bak/previous-runtime.txt")/.venv/" 'index($0, app)==1 || index($0, old)==1 {live=1} END {exit !live}'; }
for i in {1..70}; do running || break; sleep .2; done
if running; then fail '기존 따리가 종료되지 않아 새 앱으로 교체하지 않았습니다.'; fi
restore_on_error() {
    if [[ -d "$bak/Dahri.previous-bundle" ]]; then
        if [[ -d "$app" ]]; then mv "$app" "$bak/failed-build"; fi
        mv "$bak/Dahri.previous-bundle" "$app"
    fi
    open "$app" || true
}
trap restore_on_error EXIT
if [[ -f "$db" ]]; then
    ditto "$HOME/.dahri/db" "$bak/db"
    [[ "$(/usr/bin/sqlite3 "$bak/db/dahri.sqlite3" 'PRAGMA quick_check;')" == ok ]]
fi
if [[ -f "$HOME/.dahri/config.toml" ]]; then cp -p "$HOME/.dahri/config.toml" "$bak/"; fi
mv "$app" "$bak/Dahri.previous-bundle"
mv "$new" "$app"
open "$app"
trap - EXIT
after=$(trash_access 40)
printf '따리 %s 설치 완료\n기존 앱과 설정 백업 %s\n' "${sha:0:7}" "$bak"
if [[ "$before" == true && "$after" != true ]]; then
    fail '설치 후 기존 휴지통 접근을 확인하지 못했습니다. 따리의 내 Mac 관리에서 확인하세요.'
fi
case "$after" in
    true) echo '휴지통 접근 가능' ;;
    false) echo '휴지통 접근이 허용되지 않았습니다.' ;;
    unknown) fail '설치 후 따리의 응답을 확인하지 못했습니다.' ;;
esac
