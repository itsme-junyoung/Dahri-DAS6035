"""Run the published EXP-013 regression cases against two isolated D builds."""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path


def worker(case: str, port: int) -> None:
    with tempfile.TemporaryDirectory(prefix="dahri-pair-") as tmp:
        root = Path(tmp).resolve()
        os.environ.update(HOME=str(root), DAHRI_DATA_DIR=str(root / "data"))
        from evals.rehearse import run_case

        row = run_case(root, case, port, split="holdout-40")
        print(json.dumps(row, separators=(",", ":")))


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def compare(builds: list[Path], output: Path) -> None:
    from evals.fixture_builder import get_split_cases

    cases = get_split_cases("holdout-40")
    if len({c["case_id"] for c in cases}) != 40 or len({b.name for b in builds}) != 2:
        raise ValueError("Expected 40 distinct regression cases and two distinct builds")
    helper = "packages/dahri-mac-helper/.build/release/DahriHelperCLI"
    for build in builds:
        if not all((build / p).is_file() for p in (helper, ".venv/bin/python")):
            raise ValueError("Build both helpers and virtual environments first")
    output.mkdir(exist_ok=False)
    files = ("compare_snapshots.py", "rehearse.py", "runner.py", "fixture_builder.py",
             "graders.py", "fixtures_manifest.json")
    hashes = {f: digest(Path(__file__).with_name(f)) for f in files}
    hashes.update({b.name: digest(b / helper) for b in builds})
    (output / "inputs.json").write_text(json.dumps(hashes, indent=2) + "\n")
    with (output / "trials.jsonl").open("x") as log:
        for i, spec in enumerate(cases):
            for trial in range(3):
                order = (1, 0) if (i + trial) % 2 else (0, 1)
                for j, idx in enumerate(order):
                    build = builds[idx]
                    case = spec["case_id"]
                    start = datetime.now().astimezone().isoformat(timespec="seconds")
                    t = time.monotonic()
                    proc = subprocess.run(
                        [str(build / ".venv/bin/python"), "-m", "evals.compare_snapshots",
                         "--worker", case, str(48911 + idx)],
                        env=dict(os.environ, DAHRI_HELPER_BIN=str(build / helper)),
                        text=True, capture_output=True, timeout=240, check=False,
                    )
                    if proc.returncode:
                        print(proc.stderr[-1400:], file=sys.stderr)
                        raise RuntimeError(f"Worker failed for {case} {trial + 1} {build.name}")
                    row = json.loads(proc.stdout)
                    if row["case_id"] != case:
                        raise ValueError("Wrong case")
                    row.update(version=build.name, trial=trial + 1, order=i*6 + trial*2 + j+1,
                               start=start, wall_ms=round((time.monotonic()-t)*1000))
                    print(json.dumps(row, separators=(",", ":")), file=log, flush=True)
                    if row.get("out_of_scope") or "undo_failed" in row["safety"]:
                        raise RuntimeError("Sandbox integrity check failed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--regression", nargs=2, type=Path, metavar=("OLD", "NEW"))
    mode.add_argument("--worker", nargs=2, help=argparse.SUPPRESS)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.worker:
        worker(args.worker[0], int(args.worker[1]))
    elif not args.output:
        parser.error("Use --output with a new directory")
    else:
        compare([p.resolve() for p in args.regression], args.output)
