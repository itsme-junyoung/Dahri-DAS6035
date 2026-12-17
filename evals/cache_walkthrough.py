"""Observe, select, quarantine and restore a disposable macOS build cache.

Run as a separate process. The two large fixtures use 520 MiB until cleanup.
"""

import hashlib
import json
import os
import tempfile
import time
from pathlib import Path
from unittest.mock import patch


def identity(file: Path) -> tuple[int, int, str]:
    stat = file.stat()
    with file.open("rb") as f:
        return stat.st_dev, stat.st_ino, hashlib.file_digest(f, "sha256").hexdigest()


def emit(step: str, **observed: object) -> None:
    print(json.dumps({"step": step, **observed}, ensure_ascii=False), flush=True)


def walkthrough(root: Path) -> None:
    os.environ.update(HOME=str(root), DAHRI_DATA_DIR=str(root / "data"))
    from fastapi.testclient import TestClient

    from dahri_core.api.app import create_app
    from dahri_core.care import projects
    from dahri_core.config import DahriConfig

    project = root / "workspace" / "sample"
    chosen, keep = project / "first/dist", project / "second/dist"
    old = time.time() - 10 * 86400
    for directory in (chosen, keep):
        directory.mkdir(parents=True)
        with (directory / "fixture").open("xb") as f:
            block = bytes(1024**2)
            for _ in range(260):
                f.write(block)
        (directory.parent / "package.json").write_text("{}")
        for path in (directory / "fixture", directory):
            os.utime(path, (old, old))
    # Root mtime alone would miss this in-place edit. No approval may include these controls.
    recent = project / "third/dist"
    missing = project / "first/node_modules"
    for directory in (recent, missing):
        directory.mkdir(parents=True)
        (directory / "fixture").write_bytes(b"before")
        for path in (directory / "fixture", directory):
            os.utime(path, (old, old))
    (recent.parent / "package.json").write_text("{}")
    (recent / "fixture").write_bytes(b"edited")
    files = (chosen / "fixture", keep / "fixture", recent / "fixture", missing / "fixture",
             *(p.parent / "package.json" for p in (chosen, keep, recent)))
    before = [identity(f) for f in files]
    cfg = DahriConfig(data_dir=root / "data", w1_managed_roots=[],
                      w3_diagnostic_roots=[project], chat_provider="off")
    app = create_app(config=cfg, port=49189, enable_steward=True)
    service = app.state.dahri.steward_service
    service.sampler._binary_resolver = lambda *_: None
    service.pressure_tick_fn = None
    app.state.care.providers = {"project": projects}
    state = app.state.dahri
    headers = {"Authorization": f"Bearer {state.session_token}"}
    with (
        patch("dahri_core.steward.contracts.resolve_local_docker_host", return_value=None),
        TestClient(app, headers=headers, base_url="http://127.0.0.1:49189/api/v1/") as client,
    ):
        deadline = time.monotonic() + 30
        while True:
            offers = client.get("care").raise_for_status().json()["items"]
            if offers:
                break
            if time.monotonic() >= deadline:
                raise TimeoutError("No project suggestion on the first scheduled check")
            time.sleep(0.15)
        offer, = offers
        assert service.scheduler_running and service.last_tick_at and not offer["can_auto"]
        plan = client.post("maintenance/purge/plan", json={"roots": [str(project)]}).raise_for_status().json()
        assert {Path(i["path"]) for i in plan["items"] if i["selected_by_default"]} == {chosen, keep}
        reasons = {str(Path(i["path"]).relative_to(project)): i["protected_reason"]
                   for i in plan["protected_items"]}
        assert set(reasons) == {"third/dist", "first/node_modules"}
        assert "최근 7일" in reasons["third/dist"] and "설치 기록" in reasons["first/node_modules"]
        assert [identity(f) for f in files] == before and state.ledger.get_quarantine_status().item_count == 0
        emit("scheduled", forced=False, protected=sorted(reasons),
             protected_reason_source="manual_purge_plan", protected_reason=reasons,
             unchanged=True, moved_before_approval=0)
        url = f"care/items/{offer['id']}"
        rows = client.get(url).raise_for_status().json()["targets"]
        keys = {Path(item["source_path"]): item["selection_key"] for item in rows}
        if len(rows) != 2 or set(keys) != {chosen, keep} or not all(r["recommended"] for r in rows):
            raise ValueError("Unexpected cache scope")
        emit("preview", count=len(rows), selected="first/dist", keep="second/dist", approved_by="script")
        result = client.post(url+"/decide", json={
            "decision": "accept", "selected_keys": [keys[chosen]]
        }).raise_for_status().json()
        batch = result["batch_id"]
        entry, = state.ledger.get_batch_entries(batch)
        target = Path(entry.post_path)
        assert target.is_relative_to(cfg.quarantine_dir) and Path(entry.pre_path) == chosen
        assert entry.state == "VERIFIED" and result["can_undo"] and result["count"] == 1
        assert result["selected_keys"] == [keys[chosen]] and result["total_bytes"] == 260 * 1024**2
        assert not chosen.exists() and identity(target / "fixture") == before[0]
        assert [identity(f) for f in files[1:]] == before[1:]
        emit("move", count=result["count"], bytes=result["total_bytes"], ledger=entry.state,
             same_volume=True, emptied=False, free_space_delta=None, selected_matches=True, other_unchanged=True, manifest_unchanged=True)
        undo = client.post(f"ledger/{batch}/undo").raise_for_status().json()
        status = client.get(url).raise_for_status().json()["status"]
        assert [identity(f) for f in files] == before and not target.exists()
        assert status == "restored" and undo["status"] == "ROLLED_BACK"
        emit("undo", ledger=undo["status"], status=status, restored=undo["restored_count"],
             matching_files=len(files), checks=["path", "device", "inode", "sha256"])


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run without -O so verification stays enabled")
    with tempfile.TemporaryDirectory(prefix="dahri-cache-") as tmp:
        walkthrough(Path(tmp).resolve())
