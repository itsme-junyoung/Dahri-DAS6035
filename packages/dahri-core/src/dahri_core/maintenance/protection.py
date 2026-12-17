"""Clean-room Single Source of Truth (SSOT) for maintenance protection & policy sets."""

from __future__ import annotations

from pathlib import Path

# 18 login-session & active web-app Service Worker domains protected during cleanup
PROTECTED_SW_DOMAINS: frozenset[str] = frozenset(
    {
        "accounts.google.com",
        "mail.google.com",
        "drive.google.com",
        "docs.google.com",
        "github.com",
        "slack.com",
        "notion.so",
        "www.notion.so",
        "figma.com",
        "linear.app",
        "discord.com",
        "chatgpt.com",
        "claude.ai",
        "icloud.com",
        "login.microsoftonline.com",
        "kakao.com",
        "naver.com",
        "stripe.com",
    }
)

# Protected ML weight caches, headless browser engines, and core Apple system caches
PROTECTED_ML_WEIGHT_SEGMENTS: frozenset[str] = frozenset(
    {
        "huggingface",
        "torch",
        "ollama",
        "lmstudio",
        "omlx",
    }
)
PROTECTED_BROWSER_ENGINE_SEGMENTS: frozenset[str] = frozenset(
    {
        "ms-playwright",
        "puppeteer",
        "chromium",
        "playwright",
    }
)
PROTECTED_APPLE_SYSTEM_CACHE_SEGMENTS: frozenset[str] = frozenset(
    {
        "cloudkit",
        "com.apple.safari",
        "geoservices",
        "com.apple.bird",
        "com.apple.cloudd",
        "com.apple.nsurlsessiond",
    }
)
PROTECTED_CACHE_SEGMENTS: frozenset[str] = (
    PROTECTED_ML_WEIGHT_SEGMENTS
    | PROTECTED_BROWSER_ENGINE_SEGMENTS
    | PROTECTED_APPLE_SYSTEM_CACHE_SEGMENTS
)

# Critical macOS system/security/core bundles never offered for uninstall
SYSTEM_CRITICAL_BUNDLES: frozenset[str] = frozenset(
    {
        "com.apple.finder",
        "com.apple.systempreferences",
        "com.apple.systemsettings",
        "com.apple.terminal",
        "com.apple.safari",
        "com.apple.mail",
        "com.apple.mobileslideshow",
        "com.apple.photos",
        "com.apple.activitymonitor",
        "com.apple.diskutility",
        "com.apple.keychainaccess",
        "com.apple.preview",
        "com.apple.notes",
        "com.apple.reminders",
        "com.apple.ical",
        "com.apple.addressbook",
        "com.apple.appstore",
        "com.apple.corelocationagent",
        "com.das6035.dahri",
    }
)

# Non-core Apple first-party pro/dev apps user may explicitly uninstall if in user/Applications
APPLE_UNINSTALLABLE_APPS: frozenset[str] = frozenset(
    {
        "com.apple.dt.xcode",
        "com.apple.finalcut",
        "com.apple.logic10",
        "com.apple.motionapp",
        "com.apple.compressor",
        "com.apple.iwork.pages",
        "com.apple.iwork.numbers",
        "com.apple.iwork.keynote",
        "com.apple.imovieapp",
        "com.apple.garageband10",
        "com.apple.configurator.ui",
        "com.apple.testflight",
    }
)

# High-value personal/work data apps requiring conservative `keep_data` protection
DATA_PROTECTED_BUNDLES: frozenset[str] = frozenset(
    {
        "com.1password.1password",
        "com.agilebits.onepassword7",
        "com.bitwarden.desktop",
        "md.obsidian",
        "com.docker.docker",
        "com.parallels.desktop.console",
        "com.utmapp.utm",
        "io.tailscale.ipn.macsys",
        "com.raycast.macos",
        "org.pqrs.karabiner-elements.settings",
        "com.lmstudio.app",
    }
)

# 17 vendor products that ship dedicated official uninstallers / daemon removal tools
OFFICIAL_UNINSTALLER_RULES: dict[str, str] = {
    "com.adobe.": "Adobe Creative Cloud 공식 제거 도구를 함께 실행해 주세요.",
    "com.microsoft.": "Microsoft 공식 제거 안내에 따라 인증·도움 도구를 정리해 주세요.",
    "com.crowdstrike.": "CrowdStrike Falcon은 관리자 전용 공식 언인스톨러(falconctl)가 필요해요.",
    "com.sentinelone.": "SentinelOne은 MDM/관리자 전용 공식 제거 절차를 따라야 해요.",
    "com.eset.": "ESET 제품 내장 언인스톨러(.app 안 Uninstall)를 사용해 주세요.",
    "com.bitdefender.": "Bitdefender 공식 제거 도구(Bitdefender Uninstaller)를 이용해 주세요.",
    "com.malwarebytes.": "Malwarebytes 도움말 메뉴의 공식 제거 기능을 이용해 주세요.",
    "com.norton.": "Norton 공식 RemoveSymantecMacFiles 도구를 권장해요.",
    "com.mcafee.": "McAfee 공식 언인스톨러를 사용해 커널 확장을 정리해 주세요.",
    "com.kaspersky.": "Kaspersky 공식 제거 도구를 사용해 주세요.",
    "com.sophos.": "Sophos Remove Sophos Endpoint 도구를 사용해 주세요.",
    "com.trendmicro.": "Trend Micro 공식 제거 도구를 사용해 주세요.",
    "com.parallels.": "Parallels Desktop 가상 머신 이미지(.pvm) 백업을 먼저 확인해 주세요.",
    "com.vmware.": "VMware Fusion 가상 머신 폴더를 따로 백업한 뒤 진행해 주세요.",
    "org.virtualbox.": "Oracle VirtualBox 공식 dmg 안 uninstall 스크립트를 권장해요.",
    "at.obdev.littlesnitch": "Little Snitch 앱 내부 설정의 공식 제거 기능을 사용해 주세요.",
    "com.jamf.": "Jamf 관리 에이전트는 IT 관리자 또는 `jamf removeFramework`가 필요해요.",
}

# Protected preference filenames never touched during corrupt plist cleanup
PRESERVED_PLIST_PREFIXES: tuple[str, ...] = (
    "com.apple.",
    ".GlobalPreferences",
    "loginwindow",
    "com.das6035.dahri",
)

# Non-$HOME dependent EDR / Endpoint Security Darwin bundle tokens
EDR_DARWIN_PREFIXES: tuple[str, ...] = (
    "com.crowdstrike.",
    "com.sentinelone.",
    "com.microsoft.wdav",
    "com.carbonblack.",
    "com.eset.",
    "com.jamf.",
    "io.kandji.",
    "com.paloaltonetworks.",
    "com.cisco.anyconnect",
    "com.cisco.secureclient",
)

# Canonical clean/purge reproducible directory markers delegated to PolicyBroker
MAINTENANCE_BUILD_DIR_NAMES: frozenset[str] = frozenset(
    {
        "node_modules",
        ".venv",
        "venv",
        ".build",
        ".lake",
        "bin",
        "obj",
        "vendor",
        ".next",
        ".nuxt",
        ".turbo",
        ".parcel-cache",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".gradle",
        "gpucache",
        "code cache",
        "diagnosticreports",
        "saved application state",
    }
)


def match_official_uninstaller_rule(bundle_id: str | None) -> str | None:
    if not bundle_id:
        return None
    lower = bundle_id.strip().lower()
    for prefix, hint in OFFICIAL_UNINSTALLER_RULES.items():
        if lower.startswith(prefix):
            return hint
    return None


def is_protected_cache_name(path: Path) -> bool:
    """True when any path component belongs to ML weights, browser engines, or Apple core caches."""
    parts_lower = [part.lower() for part in path.parts]
    if any(part in PROTECTED_CACHE_SEGMENTS for part in parts_lower):
        return True
    # Protect SW domains inside browser ServiceWorker paths
    joined = "/".join(parts_lower)
    return ("service worker" in joined or "serviceworker" in joined) and any(
        dom in joined for dom in PROTECTED_SW_DOMAINS
    )


def is_maintenance_reproducible_candidate(path: Path) -> bool:
    """SSOT predicate authorizing validated clean/purge targets under PolicyBroker."""
    if is_protected_cache_name(path):
        return False
    parts = [p for p in path.parts if p]
    parts_lower = [p.lower() for p in parts]
    name_lower = path.name.lower()
    if name_lower in MAINTENANCE_BUILD_DIR_NAMES:
        return True
    # Decomposed SwiftPM scratch dirs (.build/{out,index-build,arm64-...,debug,release}) & Lean .lake/build
    if ".build" in parts_lower and name_lower not in {"checkouts", "repositories", ".build"}:
        return True
    if ".lake" in parts_lower and name_lower in {"build", "packages"}:
        return True
    # Match user-scope cache / logs / saved-state / container cache / app-support cache subtrees
    if len(parts_lower) >= 3:
        try:
            idx = parts_lower.index("library")
        except ValueError:
            idx = -1
        if idx >= 0 and idx + 1 < len(parts_lower):
            section = parts_lower[idx + 1]
            tail = parts_lower[idx + 2 :]
            if section in {"caches", "logs"} and len(tail) >= 1:
                return True
            if section == "saved application state" and len(tail) >= 1:
                return True
            if section == "developer" and tail and tail[0] in {"xcode", "coresimulator"} and len(tail) >= 2:
                return True
            if section == "containers" and "caches" in tail:
                return True
            if section == "application support" and any("cache" in t for t in tail):
                return True
    # CACHEDIR.TAG marker inside directory
    if path.is_dir():
        tag = path / "CACHEDIR.TAG"
        if tag.is_file() and not tag.is_symlink():
            try:
                head = tag.read_bytes()[:43]
                if head.startswith(b"Signature: 8a477f597d28d172789f06886806bc55"):
                    return True
            except OSError:
                pass
    return False
