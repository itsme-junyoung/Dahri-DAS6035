#!/usr/bin/env bash
set -euo pipefail

# Dahri 3-tier macOS codesign helper:
#   Tier 1 (default / --ad-hoc):      codesign --force --sign -  (dev & evaluator/TA demo)
#   Tier 2 (--self-signed):           local self-signed identity "com.das6035.dahri"
#   Tier 3 (--identity <id> or env):  DAHRI_CODESIGN_IDENTITY (Apple Developer cert)

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PKG_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"

MODE="ad-hoc"
IDENTITY="${DAHRI_CODESIGN_IDENTITY:-}"
PIN_FILE="$HOME/Library/Application Support/Dahri/Signing/com.das6035.dahri.identity"
BUILD_CONFIG="release"
TARGETS=()

usage() {
  cat <<'EOF'
Usage: sign-persistent.sh [--ad-hoc | --self-signed | --identity <id>] [--debug] [--target <path>]...

3-Tier Codesign Progression:
  --ad-hoc           Sign with '-' for a disposable build. Default on unconfigured Macs.
  --self-signed      Sign with local Keychain cert 'com.das6035.dahri'.
  --identity <id>    Sign with explicit Developer ID / Apple Development identity.
                     Also honored automatically when DAHRI_CODESIGN_IDENTITY is set
                     (Apple Developer certificate).
                     Otherwise use the certificate fingerprint saved in
                     ~/Library/Application Support/Dahri/Signing/com.das6035.dahri.identity.
  --debug            Locate binaries under .build/debug instead of .build/release.
  --target <path>    Sign specific binary or .app bundle (repeatable).
EOF
}

if [[ -n "${IDENTITY}" ]]; then
  MODE="identity"
fi

while [[ $# -gt 0 ]]; do
  case "$1" in
    --ad-hoc)
      MODE="ad-hoc"
      IDENTITY="-"
      shift
      ;;
    --self-signed)
      MODE="self-signed"
      IDENTITY="com.das6035.dahri"
      shift
      ;;
    --identity)
      [[ $# -ge 2 ]] || { echo "Error: --identity requires a value" >&2; exit 2; }
      MODE="identity"
      IDENTITY="$2"
      shift 2
      ;;
    --debug)
      BUILD_CONFIG="debug"
      shift
      ;;
    --target)
      [[ $# -ge 2 ]] || { echo "Error: --target requires a path" >&2; exit 2; }
      TARGETS+=("$2")
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Error: unknown argument '$1'" >&2
      usage >&2
      exit 2
      ;;
  esac
done

# Explicit build flags and the environment take precedence. A configured Mac
# must not fall back to an ad hoc build if its signing identity expires.
if [[ -z "$IDENTITY" && ( -e "$PIN_FILE" || -L "$PIN_FILE" || -e "${PIN_FILE%.identity}.source" ) ]]; then
  [[ -r "$PIN_FILE" ]] || { echo "Error: Missing Dahri signing certificate fingerprint" >&2; exit 1; }
  IDENTITY="$(cat "$PIN_FILE")"
  if [[ ! "$IDENTITY" =~ ^[A-F0-9]{40}$ ]]; then
    echo "Error: Invalid Dahri signing certificate fingerprint in $PIN_FILE" >&2
    exit 1
  fi
  MODE="identity"
fi

if [[ "${MODE}" == "ad-hoc" ]]; then
  IDENTITY="-"
fi

if [[ "${MODE}" == "self-signed" ]]; then
  if ! security find-identity -v -p codesigning 2>/dev/null | grep -Fq "${IDENTITY}"; then
    cat >&2 <<'EOF'
Error: Self-signed code signing certificate 'com.das6035.dahri' not found in Keychain.

To create it once for persistent macOS TCC/cdhash stability (personal dogfooding):
  1. Open 'Keychain Access' -> Menu 'Keychain Access' -> 'Certificate Assistant' -> 'Create a Certificate...'
  2. Name: com.das6035.dahri
  3. Identity Type: Self Signed Root
  4. Certificate Type: Code Signing
  5. Re-run: ./scripts/sign-persistent.sh --self-signed

Or fall back to ad-hoc signing for dev/demo:
  ./scripts/sign-persistent.sh --ad-hoc
EOF
    exit 1
  fi
elif [[ "${MODE}" == "identity" ]]; then
  if ! security find-identity -v -p codesigning 2>/dev/null | grep -Fq "${IDENTITY}"; then
    echo "Error: Signing identity '${IDENTITY}' not found in Keychain (checked via 'security find-identity -v -p codesigning')." >&2
    echo "Hint: Ensure your Apple Developer certificate is installed in login Keychain." >&2
    exit 1
  fi
fi

if [[ ${#TARGETS[@]} -eq 0 ]]; then
  BIN_DIR="${PKG_DIR}/.build/${BUILD_CONFIG}"
  for bin in DahriHelperCLI MenuBarLauncher; do
    if [[ -e "${BIN_DIR}/${bin}" ]]; then
      TARGETS+=("${BIN_DIR}/${bin}")
    fi
  done
fi

if [[ ${#TARGETS[@]} -eq 0 ]]; then
  echo "Error: No binaries found in ${PKG_DIR}/.build/${BUILD_CONFIG}. Run 'swift build -c ${BUILD_CONFIG}' first." >&2
  exit 1
fi

for target in "${TARGETS[@]}"; do
  if [[ ! -e "${target}" ]]; then
    echo "Error: Target does not exist: ${target}" >&2
    exit 1
  fi
  echo "[sign-persistent] mode=${MODE} target=${target}"
  codesign --force --sign "${IDENTITY}" --identifier "com.das6035.dahri" "${target}"
  codesign --verify --verbose "${target}"
done

echo "[sign-persistent] OK (${#TARGETS[@]} target(s) signed and verified)"
