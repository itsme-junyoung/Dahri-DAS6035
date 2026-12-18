"""Exercise Home against a private Darwin cache and a real Apple Clang build."""

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_clean_now import API
from test_clean_now import client as client

from dahri_core.maintenance import clang_cache
from dahri_core.maintenance.handle_guard import HandleProbeResult

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="Apple Clang and renameatx_np")


def build(cache: Path) -> None:
    home = Path.home()
    executable = home / "example"
    subprocess.run(
        [
            "/usr/bin/clang",
            "-fmodules",
            "-g",
            "-gmodules",
            "-Xclang",
            "-fno-modules-global-index",
            f"-fmodules-cache-path={cache}",
            "-I.",
            "example.m",
            "-o",
            str(executable),
        ],
        cwd=home,
        check=True,
        timeout=20,
        env={"HOME": str(home), "TMPDIR": str(home), "PATH": "/usr/bin:/bin"},
    )
    subprocess.run([str(executable)], check=True, timeout=5)


@pytest.fixture
def cache(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = Path.home()
    monkeypatch.setitem(clang_cache._INPUT_ROOTS, home, os.getuid())
    root = home / "C"
    root.mkdir(mode=0o700)
    monkeypatch.setattr("dahri_core.maintenance.clang_cache._user_cache", lambda: root)
    (home / "module.modulemap").write_text('module Sample { header "sample.h" export * }')
    (home / "sample.h").write_text("#define VALUE 42\n")
    (home / "example.m").write_text("@import Sample; int main(void) { return VALUE != 42; }")
    path = root / "clang/ModuleCache"
    build(path)
    return path


def test_rebuilds_after_one_confirmed_cleanup(client: TestClient, cache: Path) -> None:
    (module,) = cache.glob("*/*.pcm")
    sibling = cache / "Sibling-123456789ABC.swiftmodule"
    sibling.write_bytes(b"retained")
    preview = client.get(API + "/preview")
    assert "Sample" not in preview.text and str(cache) not in preview.text
    assert preview.json()["groups"] == [
        {"label": "Clang", "category": "compiler", "count": 1, "bytes": module.stat().st_size}
    ]
    request = {"token": preview.json()["token"]}
    result = client.post(API + "/run", json=request).json()
    assert result["deleted_count"] == 1 and not module.exists()
    assert sibling.read_bytes() == b"retained"
    build(cache)
    assert module.is_file()
    assert client.post(API + "/run", json=request).status_code == 403
    assert module.exists()


def test_preserves_whole_context_on_lock_or_new_dependency(client: TestClient, cache: Path) -> None:
    (module,) = cache.glob("*/*.pcm")
    token = client.get(API + "/preview").json()["token"]
    assert token
    lock = module.with_suffix(".pcm.lock")
    lock.touch()
    preview = client.get(API + "/preview").json()
    assert preview["token"] is None and preview["exclusions"][0]["reason"] == "locked"
    lock.unlink()
    (module.parent / "unrecognized.d").write_text("retain")
    preview = client.get(API + "/preview").json()
    assert preview["token"] is None and preview["exclusions"][0]["reason"] == "format"
    result = client.post(API + "/run", json={"token": token}).json()
    assert result["skipped_count"] == 1 and module.is_file()


def test_preserves_on_build_open_file_or_replacement(
    client: TestClient, cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (module,) = cache.glob("*/*.pcm")
    token = client.get(API + "/preview").json()["token"]
    assert token
    for files, commands in [([], ["swift-frontend"]), ([str(module)], []), ([], ["clang-21"])]:
        probe = HandleProbeResult("direct", frozenset(files), frozenset(commands), time.monotonic())
        with monkeypatch.context() as patch:
            patch.setattr(
                client.app.state.dahri.handle_guard, "probe", lambda current=probe, **_: current
            )
            preview = client.get(API + "/preview").json()
            assert preview["token"] is None and preview["exclusions"][0]["reason"] == "busy"
    saved = module.rename(Path.home() / "original")
    module.write_bytes(saved.read_bytes())
    result = client.post(API + "/run", json={"token": token}).json()
    assert result["skipped_count"] == 1 and module.is_file()
    module.unlink()
    module.symlink_to(saved)
    assert client.get(API + "/preview").json()["token"] is None
    assert saved.is_file()


def test_rejects_unverified_index_or_mismatched_module(client: TestClient, cache: Path) -> None:
    (module,) = cache.glob("*/*.pcm")
    index = module.parent / "modules.idx"
    index.write_bytes(b"BCGI" + bytes(4092))
    assert client.get(API + "/preview").json()["token"] is None
    index.unlink()
    module.rename(module.with_name(module.name.replace("Sample-", "Sam-")))
    assert client.get(API + "/preview").json()["token"] is None


def test_empty_context_is_hidden_then_busy_measurement_is_separate(
    client: TestClient, cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (module,) = cache.glob("*/*.pcm")
    (cache / "ABC123456789").mkdir()
    assert not client.get(API + "/preview").json()["exclusions"]
    probe = HandleProbeResult("direct", frozenset(), frozenset(["clang"]), time.monotonic())
    monkeypatch.setattr(client.app.state.dahri.handle_guard, "probe", lambda **_: probe)
    preview = client.get(API + "/preview").json()
    assert preview["groups"] == [] and preview["token"] is None
    assert preview["exclusions"][0]["occupied_bytes"] == module.stat().st_blocks * 512


@pytest.mark.parametrize("name", ["module.modulemap", "sample.h"])
@pytest.mark.parametrize("change", ["missing", "changed", "replaced"])
def test_preserves_context_when_module_input_changes(
    client: TestClient, cache: Path, name: str, change: str
) -> None:
    (module,) = cache.glob("*/*.pcm")
    token = client.get(API + "/preview").json()["token"]
    assert token
    source = Path.home() / name
    if change == "missing":
        source.unlink()
    elif change == "changed":
        source.write_text("/* changed */")
    else:
        # A same-size replacement can preserve Clang's second-resolution mtime.
        saved = source.rename(source.with_suffix(".bak"))
        shutil.copy2(saved, source)
    result = client.post(API + "/run", json={"token": token}).json()
    assert result["skipped_count"] == 1 and module.is_file()
    assert client.get(API + "/preview").json()["token"] is None


def test_ignores_untrusted_input_root(
    client: TestClient, cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delitem(clang_cache._INPUT_ROOTS, Path.home())
    preview = client.get(API + "/preview")
    assert preview.json()["token"] is None
    assert preview.json()["exclusions"][0]["reason"] == "protected"
    assert str(Path.home()) not in preview.text


def test_rejects_corrupt_input_record(client: TestClient, cache: Path) -> None:
    (module,) = cache.glob("*/*.pcm")
    contents = bytearray(module.read_bytes())
    # Damage the INPUT_FILE_HASH record after the aligned header name.
    contents[contents.index(b"sample.h") + len(b"sample.h")] ^= 1
    module.write_bytes(contents)
    assert client.get(API + "/preview").json()["token"] is None
