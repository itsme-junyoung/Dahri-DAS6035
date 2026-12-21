"""Swift text references in private ModuleCache roots, never the login user's cache."""

import os
import shutil
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_clean_now import API
from test_clean_now import client as client

from dahri_core.maintenance import clang_cache, clean_now, swift_reference
from dahri_core.maintenance.handle_guard import HandleProbeResult

pytestmark = pytest.mark.skipif(
    sys.platform != "darwin"
    or os.uname().machine != "arm64"
    or not clang_cache._DEVELOPER.is_dir(),
    reason="Selected Apple Xcode and Darwin file claims",
)


def build(home: Path, cache: Path) -> None:
    source = home / "main.swift"
    source.write_text('import Foundation\nprint(Data("Dahri".utf8).count)\n')
    env = {
        "HOME": str(home),
        "TMPDIR": str(home),
        "PATH": "/usr/bin:/bin",
        "CLANG_MODULE_CACHE_PATH": str(cache),
        "SWIFT_MODULE_CACHE_PATH": str(cache),
    }
    exe = home / "sample"
    subprocess.run(
        ["/usr/bin/swiftc", "-module-cache-path", cache, source, "-o", exe],
        cwd=home,
        env=env,
        check=True,
        timeout=45,
    )
    assert subprocess.check_output([exe], cwd=home, env=env, timeout=5) == b"5\n"


@pytest.fixture
def cache(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = Path.home() / "C"
    path = root / "clang/ModuleCache"
    path.mkdir(parents=True)
    monkeypatch.setattr(clang_cache, "_user_cache", lambda: root)
    return path


def test_confirmed_references_rebuild_after_home_cleanup(client: TestClient, cache: Path) -> None:
    build(Path.home(), cache)
    refs = {p: p.read_bytes() for p in cache.glob("*.swiftmodule")}
    assert refs and all(data.startswith(b"---\npath:") for data in refs.values())
    # Protect the parallel PCM contexts so the real Home token covers Swift alone.
    modules = list(cache.glob("*/*.pcm"))
    for context in {p.parent for p in modules}:
        (context / "unrecognized.d").touch()
    binary = cache / "PackageDescription-ABCDEF012345.swiftmodule"
    binary.write_bytes(bytes.fromhex("e29ca80e01080000") + bytes(4096))
    preview = client.get(API + "/preview")
    assert str(cache) not in preview.text and "swiftmodule" not in preview.text
    assert ("Swift PackageDescription", "protected") in {
        (row["label"], row["reason"]) for row in preview.json()["exclusions"]
    }
    size = sum(map(len, refs.values()))
    assert preview.json()["groups"] == [
        {"label": "Swift", "category": "compiler", "count": len(refs), "bytes": size}
    ]
    request = {"token": preview.json()["token"]}
    new = cache / "Swift-ABCDEFGHIJKLM.swiftmodule"
    shutil.copyfile(next(cache.glob("Swift-*.swiftmodule")), new)
    result = client.post(API + "/run", json=request).json()
    assert result["deleted_count"] == len(refs) and result["deleted_bytes"] == size
    assert result["skipped_count"] == 0 and not any(p.exists() for p in refs)
    assert new.exists() and binary.exists() and all(p.exists() for p in modules)
    build(Path.home(), cache)
    assert {p: p.read_bytes() for p in refs} == refs
    assert client.post(API + "/run", json=request).status_code == 403
    assert new.exists() and binary.exists() and all(p.exists() for p in refs)


@pytest.fixture(scope="module")
def generated(tmp_path_factory: pytest.TempPathFactory) -> Path:
    home = tmp_path_factory.mktemp("swift").resolve()
    build(home, home / "cache")
    return next((home / "cache").glob("Swift-*.swiftmodule"))


@pytest.fixture
def ref(cache: Path, generated: Path) -> Path:
    return shutil.copyfile(generated, cache / generated.name)


def test_rejects_unknown_input_or_layout(client: TestClient, ref: Path) -> None:
    original = ref.read_bytes()
    for old, new in [
        (b"version:         1", b"version:         2"),
        (b"    path:", b"    unknown:"),
        (b"sdk_relative:    true", b"sdk_relative:    false"),
        (b"usr/lib/swift/", b"../usr/lib/swift/"),
        (b"mtime:           ", b"mtime:           9"),
        (b"size:            ", b"size:            9"),
        (b"/Swift.swiftmodule/", b"/Other.swiftmodule/"),
        (b"...\n", b"...\nextra\n"),
    ]:
        assert old in original
        ref.write_bytes(original.replace(old, new))
        assert client.get(API + "/preview").json()["token"] is None
    ref.write_bytes(original)
    ref.with_name("retained").hardlink_to(ref)
    assert client.get(API + "/preview").json()["token"] is None


@pytest.mark.parametrize(
    "change",
    ["build", "open", "source_open", "lock", "held", "replaced", "link", "sdk", "missing", "inode"],
)
def test_eligibility_rechecked_at_execution(
    client: TestClient, ref: Path, change: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = client.get(API + "/preview").json()["token"]
    assert token
    original = ref.read_bytes()
    handle = None
    if change in ("build", "open", "source_open"):
        files = {"open": (str(ref),), "source_open": (original.decode().split("'")[1],)}
        probe = HandleProbeResult(
            "direct",
            frozenset(files.get(change, ())),
            frozenset(["swift-frontend"] if change == "build" else []),
            time.monotonic(),
        )
        monkeypatch.setattr(client.app.state.dahri.handle_guard, "probe", lambda **_: probe)
    elif change == "lock":
        ref.with_suffix(".swiftmodule.lock").touch()
    elif change == "held":
        handle = os.open(ref, os.O_RDONLY | os.O_EXLOCK)
    elif change in ("replaced", "link"):
        saved = ref.rename(Path.home() / "original")
        if change == "link":
            ref.symlink_to(saved)
        else:
            shutil.copy2(saved, ref)
    elif change == "sdk":
        monkeypatch.setenv("SDKROOT", str(Path.home()))
    else:
        installed = swift_reference._installed

        def changed(path: Path) -> clean_now.File:
            if change == "missing" and path.suffix == ".swiftmodule":
                raise FileNotFoundError
            proof = installed(path)
            if change == "inode" and path.suffix == ".swiftinterface":
                return replace(proof, inode=proof.inode + 1)
            return proof

        monkeypatch.setattr(swift_reference, "_installed", changed)
    try:
        result = client.post(API + "/run", json={"token": token}).json()
        assert result["deleted_count"] == 0 and result["skipped_count"] == 1
        assert ref.read_bytes() == original
    finally:
        if handle is not None:
            os.close(handle)
