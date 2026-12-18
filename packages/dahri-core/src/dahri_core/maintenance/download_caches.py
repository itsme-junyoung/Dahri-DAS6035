"""Proofs for old, isolated downloads. Never run a recipe or extract an archive."""

from __future__ import annotations

import base64
import bz2
import hashlib
import json
import lzma
import os
import re
import stat
import tarfile
import time
import tomllib
import zipfile
import zlib
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, BinaryIO

from dahri_core.maintenance.clean_now import (
    Entry,
    File,
    _complete_archive,
    _folder,
    _protected,
)
from dahri_core.maintenance.handle_guard import HandleProbeResult
from dahri_core.steward.agent_paths import agent_data_roots, overlaps_agent_data

if TYPE_CHECKING:
    from dahri_core.api.app import DahriAppState


# NuGet CachingUtility.ComputeHash uses the first 20 digest bytes and a sanitized
# URL suffix. An arbitrary feed can share the same visible suffix.
_NUGET_FEED = b"https://api.nuget.org/v3/index.json"
_NUGET_ROOT = (
    rf"(?i:{hashlib.sha256(_NUGET_FEED).hexdigest()[:40]}|{hashlib.sha1(_NUGET_FEED).hexdigest()})"
    r"\$ps:_api\.nuget\.org_v3_index\.json"
)


class _LimitReached(Exception):
    pass


class _Scan:
    def __init__(
        self, state: DahriAppState, probe: HandleProbeResult, deadline: float, remaining: int
    ) -> None:
        self.state = state
        self.probe = probe
        self.deadline = deadline
        self.remaining = remaining
        self.home = Path.home()
        self.agents = agent_data_roots()
        self.markers = state.config.sacred_fences.workspace_marker_files
        self.partial = False
        self.proofs: list[tuple[Path, File]] = []

    def tick(self) -> None:
        if time.monotonic() >= self.deadline or self.remaining <= 0:
            raise _LimitReached

    def safe(self, path: Path) -> bool:
        return (
            ".." not in path.parts
            and not _protected(self.state, path)
            and not overlaps_agent_data(path, self.agents)
            and str(path) not in self.probe.open_paths
        )

    def paths(self, folder: Path, *patterns: str) -> Iterator[Path]:
        """Enumerate only the named levels below a constant cache root."""
        self.tick()
        if not self.safe(folder):
            return
        try:
            with _folder(folder, self.markers) as fd, os.scandir(fd) as children:
                for child in children:
                    self.tick()
                    self.remaining -= 1
                    if re.fullmatch(patterns[0], child.name):
                        path = folder / child.name
                        if len(patterns) == 1:
                            yield path
                        else:
                            yield from self.paths(path, *patterns[1:])
        except FileNotFoundError:
            return
        except (OSError, ValueError):
            self.partial = True

    @contextmanager
    def opened(self, path: Path) -> Iterator[tuple[File, BinaryIO]]:
        self.tick()
        if not self.safe(path):
            raise ValueError
        with _folder(path.parent, self.markers) as fd:
            if path.parent == self.home:
                # _folder checks descendants, but .zcompdump lives directly in HOME.
                for marker in (".git", *self.markers):
                    try:
                        os.stat(marker, dir_fd=fd, follow_symlinks=False)
                    except FileNotFoundError:
                        continue
                    raise ValueError
            item = File.read(fd, path.name)
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            with os.fdopen(os.open(path.name, flags, dir_fd=fd), "rb") as stream:
                info = os.fstat(stream.fileno())
                if (
                    not stat.S_ISREG(info.st_mode)
                    or info.st_dev != os.fstat(fd).st_dev
                    or (info.st_dev, info.st_ino) != (item.device, item.inode)
                ):
                    raise ValueError
                self.proofs.append((path, item))
                yield item, stream
                if File.read(fd, path.name) != item:
                    raise ValueError

    def read(self, path: Path, limit: int = 1024**2) -> bytes:
        with self.opened(path) as (item, stream):
            if item.size > limit:
                raise ValueError
            return stream.read(item.size)

    def digest(self, stream: BinaryIO, algorithm: str = "sha256") -> str:
        h = hashlib.new(algorithm)
        stream.seek(0)
        while chunk := stream.read(1024**2):
            self.tick()
            h.update(chunk)
        return h.hexdigest()

    def tar(self, stream: BinaryIO, suffix: str) -> bool:
        stream.seek(0)
        if suffix.endswith(("gz", "tgz")):
            return _complete_archive(stream.fileno(), self.deadline)
        # Bound both the XZ dictionary and decompressed output. Never unpack to disk.
        decoder: bz2.BZ2Decompressor | lzma.LZMADecompressor
        if suffix.endswith("xz"):
            decoder = lzma.LZMADecompressor(format=lzma.FORMAT_XZ, memlimit=128 * 1024**2)
        elif suffix.endswith("bz2"):
            decoder = bz2.BZ2Decompressor()
        else:
            return False
        total = 0
        header = tail = b""
        while not decoder.eof:
            self.tick()
            block = b""
            if decoder.needs_input:
                block = stream.read(65536)
                if not block:
                    return False
            chunk = decoder.decompress(block, max_length=1024**2)
            total += len(chunk)
            if total > 1024**3:
                raise _LimitReached
            header = (header + chunk[:512])[:512]
            tail = (tail + chunk[-1024:])[-1024:]
        tarfile.TarInfo.frombuf(header, "utf-8", "surrogateescape")
        return (
            not decoder.unused_data
            and not stream.read(1)
            and total % 512 == 0
            and tail == bytes(1024)
        )

    def package_zip(self, stream: BinaryIO, manifest: str, package: str = "") -> bool:
        if os.fstat(stream.fileno()).st_size > 64 * 1024**2:
            raise _LimitReached
        stream.seek(0)
        with zipfile.ZipFile(stream) as archive:
            found = False
            total = 0
            for item in archive.infolist():
                self.tick()
                total += item.file_size
                if total > 128 * 1024**2 or item.compress_type not in (0, 8) or item.flag_bits & 1:
                    return False
                if re.fullmatch(manifest, item.filename, re.I) and 0 < item.file_size < 1024**2:
                    if package and json.loads(archive.read(item))["name"] != package:
                        return False
                    found = True
                with archive.open(item) as member:
                    while member.read(1024**2):
                        self.tick()
            return found

    def zsh(self, path: Path, stream: BinaryIO) -> bool:
        # Only compdump's arrays, widget declarations and autoload list. A header
        # alone is insufficient: a hand-edited dump may contain shell functions.
        text = stream.read(1024**2 + 1)
        if len(text) > 1024**2 or not text.endswith(b"\n"):
            return False
        lines = iter(text.decode().splitlines())
        if not re.fullmatch(r"#files: [1-9]\d*\tversion: 5\.\d+(?:\.\d+)?", next(lines, "")):
            return False
        for name in ("comps", "services", "patcomps", "postpatcomps", "compautos"):
            if next(lines, None) != "" or next(lines, None) != f"_{name}=(":
                return False
            for line in lines:
                if line == ")":
                    break
                if not re.fullmatch(r"'[^']+' '[^']*'", line):
                    return False
            else:
                return False
        rest = [line for line in lines if line]
        if rest[-2:] != ["typeset -gUa _comp_assocs", "_comp_assocs=( '' )"]:
            return False
        auto = False
        for line in rest[:-2]:
            if line.startswith("autoload -Uz "):
                auto = True
            elif not auto and re.fullmatch(
                r"zle -C _[\w.-]+ \.[\w-]+ _[\w.-]+|bindkey '[^']+' _[\w.-]+|zmodload -i zsh/complist",
                line,
            ):
                continue
            if not auto or not re.fullmatch(
                r"(?:autoload -Uz(?: \+X)?| +)(?: _[\w.-]+)+(?: \\)?", line
            ):
                return False
        return auto

    def installed_binary(self, path: Path) -> bool:
        with self.opened(path) as (item, binary):
            return (
                item.size > 32
                and bool(os.fstat(binary.fileno()).st_mode & 0o111)
                and binary.read(4) in (b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe")
            )

    def runtime(self, path: Path, stream: BinaryIO) -> bool:
        root = path.parent.parent
        version = ".".join(path.name.split("-")[1].split(".")[:3])
        short = version.rsplit(".", 1)[0]
        if root.name == ".pyenv":
            tool, exe, base = (
                "python-build",
                "python" + short,
                "www.python.org/ftp/python/" + version,
            )
        else:
            tool, exe, base = "ruby-build", "ruby", "cache.ruby-lang.org/pub/ruby/" + short
        recipe = self.read(root / "plugins" / tool / "share" / tool / version).decode()
        if not self.installed_binary(root / "versions" / version / "bin" / exe):
            return False
        prefix = path.name.split("-")[0]
        spec = f'install_package "{prefix}-{version}" "https://{base}/{path.name}#{self.digest(stream)}"'
        return any(
            line.strip().startswith(spec + " ") for line in recipe.splitlines()
        ) and self.tar(stream, path.name)

    def rust(self, path: Path, stream: BinaryIO) -> bool:
        if path.name != self.digest(stream):
            return False
        for toolchain in self.paths(
            self.home / ".rustup/toolchains",
            r"(?:stable|beta|nightly|\d+\.\d+\.\d+)-(?:aarch64|x86_64)-apple-darwin",
        ):
            lib = toolchain / "lib/rustlib"
            target = toolchain.name.split("-", 1)[1]
            manifest = tomllib.loads(
                self.read(lib / "multirust-channel-manifest.toml", 4 * 1024**2).decode()
            )
            if manifest["manifest-version"] != "2":
                continue
            for name in self.read(lib / "components").decode().splitlines():
                component = name.removesuffix("-" + target)
                if component not in ("cargo", "rustc"):
                    continue
                record = manifest["pkg"][component]["target"][target]
                for prefix, suffix in (("xz_", "xz"), ("", "gz")):
                    if record["available"] is not True or record.get(prefix + "hash") != path.name:
                        continue
                    url = record[prefix + "url"]
                    if not re.fullmatch(
                        rf"https://static\.rust-lang\.org/dist/(?:[0-9-]+/)?{component}-[\w.-]+-{target}\.tar\.{suffix}",
                        url,
                    ):
                        continue
                    if (
                        f"file:bin/{component}"
                        not in self.read(lib / ("manifest-" + name)).decode().splitlines()
                    ):
                        continue
                    return self.installed_binary(toolchain / "bin" / component) and self.tar(
                        stream, suffix
                    )
        return False

    def arduino(self, path: Path, stream: BinaryIO) -> bool:
        root = self.home / "Library/Arduino15"
        index = json.loads(self.read(root / "package_index.json", 8 * 1024**2))
        for package in index["packages"]:
            if package["name"] != "arduino":
                continue
            for entry in package["platforms"]:
                if entry["archiveFileName"] != path.name:
                    continue
                arch, version = entry["architecture"], entry["version"]
                if not re.fullmatch(r"[a-z0-9_]+", arch) or not re.fullmatch(
                    r"\d+\.\d+\.\d+", version
                ):
                    continue
                base = root / "packages/arduino/hardware" / arch / version
                metadata = json.loads(self.read(base / "installed.json", 4 * 1024**2))
                keys = ("architecture", "version", "archiveFileName", "url", "checksum", "size")
                return (
                    entry["url"].startswith("https://downloads.arduino.cc/")
                    and str(entry["size"]) == str(os.fstat(stream.fileno()).st_size)
                    and any(
                        p["name"] == "arduino"
                        and any(all(row[k] == entry[k] for k in keys) for row in p["platforms"])
                        for p in metadata["packages"]
                    )
                    and "version=" + version
                    in self.read(base / "platform.txt").decode().splitlines()
                    and entry["checksum"] == "SHA-256:" + self.digest(stream)
                    and self.tar(stream, path.name)
                )
        return False

    def nuget(self, path: Path, stream: BinaryIO) -> bool:
        name, *version = path.name[6:-4].rsplit(".", 3)
        package = self.home / ".nuget/packages" / name / ".".join(version)
        nupkg = path.name[6:-4] + ".nupkg"
        if json.loads(self.read(package / ".nupkg.metadata"))["version"] != 2:
            return False
        checksum = base64.b64decode(
            self.read(package / (nupkg + ".sha512")).strip(), validate=True
        ).hex()
        with self.opened(package / nupkg) as (_, copy):
            return checksum == self.digest(copy, "sha512") == self.digest(
                stream, "sha512"
            ) and self.package_zip(stream, re.escape(name) + r"\.nuspec")

    def composer(self, path: Path, stream: BinaryIO) -> bool:
        vendor, project = path.parts[-3:-1]
        package = vendor + "/" + project
        root = path.parents[3] / "repo/https---repo.packagist.org"
        index = json.loads(self.read(root / f"provider-{vendor}~{project}.json", 4 * 1024**2))
        for row in index["packages"][package]:
            dist = row.get("dist") or {}
            url = dist.get("url", "")
            if (
                row.get("name") == package
                and dist.get("type") == "zip"
                and re.fullmatch(
                    r"https://api\.github\.com/repos/[\w.-]+/[\w.-]+/zipball/[0-9a-f]{40}", url
                )
                and hashlib.sha1(url.encode()).hexdigest() == path.stem
                and dist.get("shasum") == self.digest(stream, "sha1")
            ):
                return self.package_zip(stream, r"[^/]+/composer\.json", package)
        return False

    def conda(self, path: Path, stream: BinaryIO) -> bool:
        name = path.name.removesuffix(".tar.bz2")
        info = path.parent / name / "info"
        record = json.loads(self.read(info / "repodata_record.json"))
        index = json.loads(self.read(info / "index.json"))
        paths = json.loads(self.read(info / "paths.json"))
        if paths["paths_version"] != 1 or not paths["paths"]:
            return False
        for row in paths["paths"]:
            self.tick()
            self.remaining -= 1
            relative = Path(row["_path"])
            if (
                relative.is_absolute()
                or not relative.parts
                or relative.parts[0] == "info"
                or ".." in relative.parts
                or row["path_type"] != "hardlink"
            ):
                return False
            with self.opened(info.parent / relative) as (_, copy):
                if self.digest(copy) != row["sha256"]:
                    return False
        return (
            record["fn"] == path.name
            and "-".join(record[k] for k in ("name", "version", "build")) == name
            and all(index[k] == record[k] for k in ("name", "version", "build"))
            and record["sha256"] == self.digest(stream)
            and self.tar(stream, path.name)
        )

    def opam(self, path: Path, stream: BinaryIO) -> bool:
        if path.parent.name != path.name[:2] or path.name != self.digest(stream):
            return False
        digest = self.digest(stream, "sha512")
        with self.opened(path.parents[2] / "sha512" / digest[:2] / digest) as (_, copy):
            return self.digest(copy, "sha512") == digest and self.tar(stream, "gz")


def scan_downloads(
    state: DahriAppState, probe: HandleProbeResult, deadline: float, remaining: int, slots: int
) -> tuple[list[Entry], bool]:
    s = _Scan(state, probe, deadline, remaining)
    entries: list[Entry] = []
    home = s.home

    def visit(
        label: str,
        commands: tuple[str, ...],
        validate: Callable[[Path, BinaryIO], bool],
        paths: Iterator[Path],
    ) -> None:
        if probe.running_commands.intersection(commands):
            return
        for path in paths:
            if len(entries) >= slots:
                raise _LimitReached
            try:
                s.proofs.clear()
                with s.opened(path) as (item, stream):
                    valid = validate(path, stream)
                s.tick()
                if valid:
                    entries.append(
                        Entry(label, commands, path.parent, (item,), proofs=tuple(s.proofs[1:]))
                    )
            except TimeoutError as exc:
                raise _LimitReached from exc
            except (
                FileNotFoundError,
                ValueError,
                KeyError,
                IndexError,
                TypeError,
                AttributeError,
                EOFError,
                RecursionError,
                tarfile.HeaderError,
                lzma.LZMAError,
                zlib.error,
                zipfile.BadZipFile,
                NotImplementedError,
            ):
                continue
            except OSError:
                s.partial = True

    try:
        visit("zsh", ("zsh", "-zsh"), s.zsh, iter([home / ".zcompdump"]))
        visit(
            "pyenv",
            ("pyenv", "python-build", "pyenv-install", "make"),
            s.runtime,
            s.paths(home / ".pyenv/cache", r"Python-\d+\.\d+\.\d+\.(?:tar\.xz|tgz)"),
        )
        visit(
            "rbenv",
            ("rbenv", "ruby-build", "rbenv-install", "make"),
            s.runtime,
            s.paths(home / ".rbenv/cache", r"ruby-\d+\.\d+\.\d+\.tar\.gz"),
        )
        visit(
            "rustup",
            ("rustup", "rustc", "cargo", "rustup-init"),
            s.rust,
            s.paths(home / ".rustup/downloads", r"[a-f0-9]{64}"),
        )
        visit(
            "Arduino",
            ("arduino", "arduino ide", "arduino-cli", "arduino-builder"),
            s.arduino,
            s.paths(home / "Library/Arduino15/staging/packages", r"[\w.-]+\.tar\.(?:gz|bz2|xz)"),
        )
        visit(
            "NuGet",
            ("dotnet", "mono", "msbuild", "nuget", "nuget.exe", "msbuild.exe"),
            s.nuget,
            s.paths(
                home / ".local/share/NuGet/http-cache",
                _NUGET_ROOT,
                r"nupkg_[a-z0-9][a-z0-9_.-]*\.\d+\.\d+\.\d+\.dat",
            ),
        )
        for root in ("Library/Caches/composer/files", ".composer/cache/files"):
            part = r"[a-z0-9][a-z0-9_.-]*"
            visit(
                "Composer",
                ("composer", "php"),
                s.composer,
                s.paths(home / root, part, part, r"[0-9a-f]{40}\.zip"),
            )
        for root in ("miniconda3", "anaconda3", "miniforge3"):
            visit(
                "Conda",
                ("conda", "micromamba", "mamba", "conda.exe"),
                s.conda,
                s.paths(home / root / "pkgs", r"[a-zA-Z0-9_.-]+-[\w.]+-[\w.]+\.tar\.bz2"),
            )
        visit(
            "opam",
            ("opam",),
            s.opam,
            s.paths(home / ".opam/download-cache/sha256", r"[a-f0-9]{2}", r"[a-f0-9]{64}"),
        )
    except _LimitReached:
        return entries, True
    return entries, s.partial
