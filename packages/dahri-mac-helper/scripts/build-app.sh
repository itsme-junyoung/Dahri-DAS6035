#!/usr/bin/env bash
set -euo pipefail

# Build and sign a standalone double-clickable macOS app bundle at dist/Dahri.app.
# Forwards signing tier flags (--ad-hoc | --self-signed | --identity <id>) to sign-persistent.sh.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PKG_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
REPO_ROOT="$(cd "${PKG_DIR}/../.." && pwd)"

SIGN_ARGS=()
SKIP_UI=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --ad-hoc|--self-signed)
      SIGN_ARGS+=("$1")
      shift
      ;;
    --identity)
      [[ $# -ge 2 ]] || { echo "Error: --identity requires a value" >&2; exit 2; }
      SIGN_ARGS+=("$1" "$2")
      shift 2
      ;;
    --skip-ui)
      SKIP_UI=1
      shift
      ;;
    -h|--help)
      cat <<'EOF'
Usage: build-app.sh [--ad-hoc | --self-signed | --identity <id>] [--skip-ui]

Builds dist/Dahri.app containing:
  - Contents/MacOS/MenuBarLauncher   (native AppKit + WKWebView Control Center)
  - Contents/Helpers/DahriHelperCLI  (Swift 6 FSEvents/Vision OCR/PDFKit/APFS helper)
  - Contents/Resources/AppIcon.icns  (Hangul 'ㄷ' Archivist mascot icon)
  - Contents/Resources/MenuBar{Rest,Active}{,@2x}.png (18pt monochrome templates)
  - Contents/Info.plist (with TCC usage descriptions and DahriWorkspaceRoot)
EOF
      exit 0
      ;;
    *)
      echo "Error: unknown argument '$1'" >&2
      exit 2
      ;;
  esac
done

UI_DIR="${REPO_ROOT}/packages/dahri-ui"
UI_DIST="${UI_DIR}/dist/index.html"
if [[ "${SKIP_UI}" -eq 0 ]]; then
  NEEDS_UI_BUILD=0
  if [[ ! -f "${UI_DIST}" ]]; then
    NEEDS_UI_BUILD=1
  else
    UI_WATCH_PATHS=()
    for candidate in \
      "${UI_DIR}/src" \
      "${UI_DIR}/public" \
      "${UI_DIR}/index.html" \
      "${UI_DIR}/package.json" \
      "${UI_DIR}/vite.config.ts"
    do
      if [[ -e "${candidate}" ]]; then
        UI_WATCH_PATHS+=("${candidate}")
      fi
    done
    if [[ ${#UI_WATCH_PATHS[@]} -gt 0 ]]; then
      NEWER_UI_FILE="$(find "${UI_WATCH_PATHS[@]}" -type f -newer "${UI_DIST}" -print -quit 2>/dev/null || true)"
      if [[ -n "${NEWER_UI_FILE}" ]]; then
        NEEDS_UI_BUILD=1
      fi
    fi
  fi
  if [[ "${NEEDS_UI_BUILD}" -eq 1 ]]; then
    echo "[build-app] Building React 19 Control Center static bundle..."
    pnpm --dir "${UI_DIR}" build
  fi
fi

echo "[build-app] Compiling Swift 6 release binaries (MenuBarLauncher + DahriHelperCLI)..."
swift build -c release --package-path "${PKG_DIR}"

BIN_DIR="${PKG_DIR}/.build/release"
APP_DIR="${REPO_ROOT}/dist/Dahri.app"
CONTENTS_DIR="${APP_DIR}/Contents"
MACOS_DIR="${CONTENTS_DIR}/MacOS"
HELPERS_DIR="${CONTENTS_DIR}/Helpers"
RESOURCES_DIR="${CONTENTS_DIR}/Resources"

rm -rf "${APP_DIR}"
mkdir -p "${MACOS_DIR}" "${HELPERS_DIR}" "${RESOURCES_DIR}"

cp "${BIN_DIR}/MenuBarLauncher" "${MACOS_DIR}/MenuBarLauncher"
cp "${BIN_DIR}/DahriHelperCLI" "${HELPERS_DIR}/DahriHelperCLI"
chmod 755 "${MACOS_DIR}/MenuBarLauncher" "${HELPERS_DIR}/DahriHelperCLI"

# Populate Info.plist with workspace root for Finder/Spotlight launchd resolution
python3 - "${PKG_DIR}/Info.plist" "${CONTENTS_DIR}/Info.plist" "${REPO_ROOT}" <<'PY'
import sys
from pathlib import Path

src, dst, root = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
content = src.read_text(encoding="utf-8").replace("__DAHRI_WORKSPACE_ROOT__", root)
dst.write_text(content, encoding="utf-8")
PY

printf 'APPL????' > "${CONTENTS_DIR}/PkgInfo"

# Build AppIcon.icns from committed Hangul 'ㄷ' Archivist AppIconSource.png via sips + iconutil
BRAND_RES_DIR="${PKG_DIR}/Resources"
cp -R "${BRAND_RES_DIR}/"{en,ko}.lproj "${RESOURCES_DIR}/"
APP_ICON_SOURCE="${BRAND_RES_DIR}/AppIconSource.png"
if [[ ! -f "${APP_ICON_SOURCE}" ]]; then
  echo "Error: missing ${APP_ICON_SOURCE} (run uv run python scripts/build_brand_assets.py)" >&2
  exit 1
fi

ICON_TMP="$(mktemp -d)"
trap 'rm -rf "${ICON_TMP}"' EXIT
ICONSET_DIR="${ICON_TMP}/AppIcon.iconset"
mkdir -p "${ICONSET_DIR}"

for sz in 16 32 128 256 512; do
  /usr/bin/sips -z "${sz}" "${sz}" "${APP_ICON_SOURCE}" --out "${ICONSET_DIR}/icon_${sz}x${sz}.png" >/dev/null
  sz2=$((sz * 2))
  /usr/bin/sips -z "${sz2}" "${sz2}" "${APP_ICON_SOURCE}" --out "${ICONSET_DIR}/icon_${sz}x${sz}@2x.png" >/dev/null
done
/usr/bin/iconutil -c icns "${ICONSET_DIR}" -o "${RESOURCES_DIR}/AppIcon.icns"

# Bundle 18pt monochrome menu bar template PNGs strictly BEFORE signing
for asset in MenuBarRest.png MenuBarRest@2x.png MenuBarActive.png MenuBarActive@2x.png; do
  SRC_ASSET="${BRAND_RES_DIR}/${asset}"
  if [[ ! -f "${SRC_ASSET}" ]]; then
    echo "Error: missing ${SRC_ASSET} (run uv run python scripts/build_brand_assets.py)" >&2
    exit 1
  fi
  cp "${SRC_ASSET}" "${RESOURCES_DIR}/${asset}"
done

# Inside-out signing: sign nested DahriHelperCLI first, then Dahri.app bundle
if [[ ${#SIGN_ARGS[@]} -gt 0 ]]; then
  "${SCRIPT_DIR}/sign-persistent.sh" "${SIGN_ARGS[@]}" --target "${HELPERS_DIR}/DahriHelperCLI"
  "${SCRIPT_DIR}/sign-persistent.sh" "${SIGN_ARGS[@]}" --target "${APP_DIR}"
else
  "${SCRIPT_DIR}/sign-persistent.sh" --target "${HELPERS_DIR}/DahriHelperCLI"
  "${SCRIPT_DIR}/sign-persistent.sh" --target "${APP_DIR}"
fi

codesign --verify --deep --strict --verbose=2 "${APP_DIR}"
echo "[build-app] Built and verified macOS app bundle: ${APP_DIR}"
