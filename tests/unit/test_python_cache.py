"""Apple Python bytecode through the authenticated Home action in a private HOME."""

import subprocess
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_clean_now import API
from test_clean_now import client as client

from dahri_core.maintenance.handle_guard import HandleProbeResult

PYTHON = Path(
    "/Applications/Xcode.app/Contents/Developer/Library/Frameworks/"
    "Python3.framework/Versions/3.9/bin/python3.9"
)
pytestmark = pytest.mark.skipif(not PYTHON.is_file(), reason="requires Xcode Python 3.9")


def compile_colorsys() -> Path:
    prefix = Path.home() / "Library/Caches/com.apple.python"
    output = subprocess.check_output(
        [
            str(PYTHON),
            "-I",
            "-S",
            "-X",
            f"pycache_prefix={prefix}",
            "-c",
            "import sys, colorsys; sys.path.append(sys.prefix+'/lib/python3.9/site-packages'); "
            "import pip; assert colorsys.hsv_to_rgb(0,1,1)==(1,0,0); print(colorsys.__cached__)",
        ],
        cwd=Path.home(),
        env={"HOME": str(Path.home())},
        text=True,
        timeout=10,
    )
    target = Path(output.strip())
    assert target.is_relative_to(prefix) and target.is_file()
    return target


def test_real_python_import_regenerates_deleted_bytecode(client: TestClient) -> None:
    target = compile_colorsys()
    original = target.read_bytes()
    preview = client.get(API + "/preview")
    assert str(target) not in preview.text
    (group,) = preview.json()["groups"]
    assert group["label"] == "Apple Python" and group["category"] == "compiler"
    assert group["count"] == len(
        list((Path.home() / "Library/Caches/com.apple.python").rglob("*.pyc"))
    )
    grant = {"token": preview.json()["token"]}
    result = client.post(API + "/run", json=grant).json()
    assert result["deleted_count"] == group["count"] and result["deleted_bytes"] == group["bytes"]
    assert not target.exists()
    assert compile_colorsys().read_bytes() == original
    assert client.post(API + "/run", json=grant).status_code == 403
    assert target.exists()


def make_site_package(*modules: str) -> tuple[Path, Path]:
    site = Path.home() / "Library/Python/3.9/lib/python/site-packages"
    site.mkdir(parents=True)
    for module in modules:
        (site / (module + ".py")).write_text("answer = 42\n")
    prefix = Path.home() / "Library/Caches/com.apple.python"
    subprocess.run(
        [
            str(PYTHON),
            "-I",
            "-S",
            "-B",
            "-c",
            "import sys; sys.pycache_prefix = sys.argv[1]; sys.path.insert(0, sys.argv[2]); "
            "sys.dont_write_bytecode = False; "
            "assert all(__import__(m).answer == 42 for m in sys.argv[3:])",
            str(prefix),
            str(site),
            *modules,
        ],
        check=True,
        cwd=Path.home(),
        env={"HOME": str(Path.home())},
        timeout=10,
    )
    return site, prefix / site.relative_to("/")


def test_only_source_backed_matching_installed_modules(client: TestClient) -> None:
    site, cache = make_site_package("good", "orphan", "stale", "wrong", "truncated", "fake")
    (site / "orphan.py").unlink()
    (site / "stale.py").write_text("answer = 0")
    wrong = cache / "wrong.cpython-39.pyc"
    wrong.write_bytes(b"abcd" + wrong.read_bytes()[4:])
    truncated = cache / "truncated.cpython-39.pyc"
    truncated.write_bytes(truncated.read_bytes()[:24])
    good = cache / "good.cpython-39.pyc"
    (cache / "fake.cpython-39.pyc").write_bytes(good.read_bytes())
    (cache / "credentials.json").write_bytes(good.read_bytes())
    local = Path.home() / "project/__pycache__/good.cpython-39.pyc"
    local.parent.mkdir(parents=True)
    local.write_bytes(good.read_bytes())
    kept = {p: p.read_bytes() for p in [local, *cache.iterdir(), *site.iterdir()] if p != good}
    preview = client.get(API + "/preview").json()
    assert preview["groups"] == [
        {"label": "Apple Python", "count": 1, "category": "compiler", "bytes": good.stat().st_size}
    ]
    assert {
        item["reason"] for item in preview["exclusions"] if item["label"] == "Apple Python"
    } == {"format", "unverified"}
    result = client.post(API + "/run", json={"token": preview["token"]}).json()
    assert result["deleted_count"] == 1 and not good.exists()
    assert all(path.read_bytes() == content for path, content in kept.items())


def test_run_revalidates_sources_links_handles_and_replacements(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    site, cache = make_site_package("source", "linked", "openfile", "changed", "active", "added")
    added = cache / "added.cpython-39.pyc"
    content = added.read_bytes()
    added.unlink()
    preview = client.get(API + "/preview").json()
    assert preview["groups"][0]["count"] == 5
    added.write_bytes(content)
    source = site / "source.py"
    source.symlink_to(source.rename(site / "original"))
    linked = cache / "linked.cpython-39.pyc"
    (cache / "copy").hardlink_to(linked)
    changed = cache / "changed.cpython-39.pyc"
    replacement = cache / "replacement"
    replacement.write_bytes(changed.read_bytes())
    replacement.replace(changed)
    opened = frozenset({str(cache / "openfile.cpython-39.pyc").upper(), str(site / "active.py")})
    monkeypatch.setattr(
        client.app.state.dahri.handle_guard,
        "probe",
        lambda **_: HandleProbeResult("direct", opened, frozenset({"python3"}), time.monotonic()),
    )
    fresh = client.get(API + "/preview").json()
    assert fresh["groups"][0]["count"] == 2
    reasons = {x["reason"] for x in fresh["exclusions"] if x["label"] == "Apple Python"}
    assert {"busy", "protected"} <= reasons
    result = client.post(API + "/run", json={"token": preview["token"]}).json()
    assert result["deleted_count"] == 0 and result["skipped_count"] == 5
    assert len(list(cache.glob("*.pyc"))) == 6 and source.is_symlink()


def test_workspace_marker_added_after_preview_preserves_bytecode(client: TestClient) -> None:
    _, cache = make_site_package("keep")
    token = client.get(API + "/preview").json()["token"]
    assert token
    (cache / "pyproject.toml").touch()
    preview = client.get(API + "/preview").json()
    assert preview["token"] is None
    assert any(
        item["label"] == "Apple Python" and item["reason"] == "protected"
        for item in preview["exclusions"]
    )
    result = client.post(API + "/run", json={"token": token}).json()
    assert result["deleted_count"] == 0 and (cache / "keep.cpython-39.pyc").exists()
