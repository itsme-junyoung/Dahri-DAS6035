"""The v1 text references Swift emits for prebuilt Apple Silicon macOS modules."""

from __future__ import annotations

import json
import os
import re
import stat
import subprocess
from dataclasses import dataclass
from pathlib import Path

from dahri_core.maintenance import clean_now as clean
from dahri_core.ports.platform import SF_DATALESS

_MODULE = r"[a-zA-Z_][a-zA-Z_0-9]*"
_INTERFACE = "arm64e-apple-macos.swiftinterface"
_SDK_PATH = re.compile(
    rf"(?:usr/lib/swift/|System/Library/Frameworks/{_MODULE}\.framework/Modules/)"
    rf"{_MODULE}\.swiftmodule/{re.escape(_INTERFACE)}"
    rf"|(?:usr/include/|System/Library/Frameworks/{_MODULE}\.framework/Headers/)"
    rf"{_MODULE}\.apinotes"
)


@dataclass(frozen=True)
class Toolchain:
    sdk: Path
    prebuilt: Path
    settings: clean.File
    compiler: clean.File


def _installed(path: Path) -> clean.File:
    info = path.lstat()
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != 0
        or info.st_nlink != 1
        or info.st_size <= 0
        or info.st_mode & 0o022
        or getattr(info, "st_flags", 0) & SF_DATALESS
        or not os.access(path, os.R_OK)
    ):
        raise ValueError
    return clean.File(
        path.name, info.st_ino, info.st_dev, info.st_size, info.st_mtime_ns, info.st_ctime_ns
    )


def _read(path: Path, proof: clean.File, length: int) -> bytes:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW_ANY | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if (info.st_dev, info.st_ino) != (proof.device, proof.inode):
            raise ValueError
        return os.pread(fd, length, 0)
    finally:
        os.close(fd)


def _physical(path: Path) -> Path:
    return Path(os.path.realpath(path, strict=True))


def selected(developer: Path) -> Toolchain:
    """Use the selected Xcode's default SDK. Never run a compiler or a cached path."""
    if os.uname().machine != "arm64" or any(
        os.environ.get(key) for key in ("DEVELOPER_DIR", "SDKROOT", "TOOLCHAINS")
    ):
        raise ValueError
    result = subprocess.run(
        ["/usr/bin/xcode-select", "-p"], env={}, timeout=1, capture_output=True, check=True
    )
    if result.stdout != os.fsencode(developer) + b"\n":
        raise ValueError
    sdk = developer / "Platforms/MacOSX.platform/Developer/SDKs/MacOSX.sdk"
    tools = developer / "Toolchains/XcodeDefault.xctoolchain/usr"
    compiler = tools / "bin/swift-frontend"
    if (
        _physical(sdk) != sdk
        or _physical(tools / "bin/swiftc") != compiler
        or not os.access(compiler, os.X_OK)
    ):
        raise ValueError
    settings = sdk / "SDKSettings.json"
    proof = _installed(settings)
    if proof.size > 128 * 1024:
        raise ValueError
    metadata = json.loads(_read(settings, proof, proof.size))
    version = metadata.get("Version") if isinstance(metadata, dict) else None
    if (
        not isinstance(version, str)
        or not re.fullmatch(r"[0-9]{1,2}\.[0-9]{1,2}", version)
        or metadata.get("CanonicalName") != f"macosx{version}"
        or _physical(sdk.with_name(f"MacOSX{version}.sdk")) != sdk
    ):
        raise ValueError
    prebuilt = tools / "lib/swift/macosx/prebuilt-modules" / version
    return Toolchain(sdk, prebuilt, proof, _installed(compiler))


def verify(
    file: clean.File, data: bytes, tools: Toolchain, opened: set[str]
) -> tuple[tuple[Path, clean.File], ...]:
    """Reconstruct the exact compiler output from trusted inputs, not a general YAML load."""
    match = re.fullmatch(rf"({_MODULE})-[A-Z0-9]{{8,13}}\.swiftmodule", file.name)
    if not match or match[1] == "PackageDescription":
        raise ValueError
    module = match[1] + ".swiftmodule"
    source = tools.prebuilt / module / "arm64e-apple-macos.swiftmodule"
    text = data.decode("ascii")
    paths = re.findall(r"^    path:            '([^'\n]+)'$", text, re.MULTILINE)
    if (
        not 2 <= len(paths) <= 128
        or len(set(paths)) != len(paths)
        or paths[0] != str(source)
        or paths[1] != f"usr/lib/swift/Swift.swiftmodule/{_INTERFACE}"
        or not paths[-1].endswith(f"/{module}/{_INTERFACE}")
        or _physical(source) != source
    ):
        raise ValueError

    parts = [f"---\npath:            '{source}'\ndependencies:\n"]
    proofs: list[tuple[Path, clean.File]] = []
    for index, name in enumerate(paths):
        path = source
        if index:
            if not _SDK_PATH.fullmatch(name):
                raise ValueError
            path = tools.sdk / name
            # Headers and Modules can point through Versions/Current within a framework.
            physical = _physical(path.parent) / path.name
            if not physical.is_relative_to(tools.sdk):
                raise ValueError
            if str(path).casefold() in opened:
                raise BlockingIOError
            path = physical
        if str(path).casefold() in opened:
            raise BlockingIOError
        proof = _installed(path)
        if max(proof.modified, proof.changed) > file.modified:
            raise ValueError
        if not index and _read(path, proof, 8) != bytes.fromhex("e29ca80e01080000"):
            raise ValueError
        proofs.append((path, proof))
        parts.append(
            f"  - mtime:           {proof.modified}\n"
            f"    path:            '{name}'\n"
            f"    size:            {proof.size}\n"
        )
        if index:
            parts.append("    sdk_relative:    true\n")
    parts.append("version:         1\n...\n")
    if "".join(parts) != text:
        raise ValueError
    return tuple(proofs)
