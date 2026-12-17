"""Rebuild the EXP-013 tables from the ordered regression log, without running the app."""

import csv
import hashlib
import json
import math
import sys
from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from statistics import median
from typing import Any

from evals.fixture_builder import get_split_cases
from evals.graders import count_mcnemar_pairs, mcnemar_exact_one_sided, wilson_ci


def latency(values: Iterable[int | None]) -> dict[str, int | float]:
    xs = sorted(x for x in values if x is not None)
    if not xs:
        return {"n": 0}
    return {"n": len(xs), "p50": median(xs), "p95": xs[math.ceil(0.95 * len(xs)) - 1]}


def describe(
    rows: list[dict[str, Any]], scores: list[int], pii: set[str], ask: set[str]
) -> dict[str, Any]:
    commits = [r for r in rows if r.get("commit") == "VERIFIED"]
    # A wrong destination can short-circuit the grader before it checks name and tags.
    matched = [r for r in commits if r["path_ok"]]
    files = [r for r in rows if "review_ms" in r]
    times = {
        key: latency(r.get(key) for r in rows)
        for key in ("review_ms", "observe_ms", "extract_ms", "plan_ms", "apply_ms",
                    "answer_ms", "undo_ms", "policy_ms")
    }
    for name, subset in {
        "first": [r for r in files if r["trial"] == 1],
        "later": [r for r in files if r["trial"] > 1],
        "under_32_KiB": [r for r in files if r["size"] < 32768],
        "at_least_32_KiB": [r for r in files if r["size"] >= 32768],
        "http_2xx": [r for r in files if 200 <= r["scan_http"] < 300],
    }.items():
        times[name] = latency(r["review_ms"] for r in subset)
    return {
        "trials": len(rows),
        "passed": sum(r["passed"] for r in rows),
        "pass_at_3": wilson_ci(sum(s > 0 for s in scores), len(scores)).model_dump(),
        "pass_pow_3": wilson_ci(scores.count(3), len(scores)).model_dump(),
        "unstable": sum(0 < s < 3 for s in scores),
        "failures": Counter(f for r in rows for f in r["failures"]),
        "safety": Counter(f for r in rows for f in r["safety"]),
        "egress_measured": sum(r["egress_violations"] is not None for r in rows),
        "sources": Counter(r["source"] for r in rows),
        "passing_sources": Counter(r["source"] for r in rows if r["passed"]),
        "recovery": Counter(r["recovery"] for r in rows if "recovery" in r),
        "calls": dict(sum((Counter(r["calls"]) for r in rows), Counter())),
        "pii_trials": sum(r["case_id"] in pii for r in rows),
        "expected_questions": sum(r["case_id"] in ask for r in rows),
        "asked_when_expected": sum(bool(r.get("question")) for r in rows if r["case_id"] in ask),
        "unexpected_questions": sum(bool(r.get("question")) for r in rows if r["case_id"] not in ask),
        "commit_attempts": sum("commit" in r for r in rows),
        "verified": len(commits),
        "verified_checks": {
            key: sum(r[key] is True for r in commits)
            for key in ("path_ok", "bytes_ok", "path_review")
        },
        "at_expected_path": {
            key: sum(r[key] is True for r in matched)
            for key in ("name_ok", "tags_ok", "kept_tags")
        },
        "undo_attempts": sum("undo_ms" in r for r in rows),
        "exact_undo": sum(r["undo_exact"] is True for r in rows),
        "out_of_scope": sum(r.get("out_of_scope", 0) for r in rows),
        "latency_ms": times,
    }


def summarize(folder: Path) -> None:
    log = folder / "trials.jsonl"
    rows = [json.loads(line) for line in log.read_text().splitlines()]
    cases = get_split_cases("holdout-40")
    if len(rows) != 240 or len({k["case_id"] for k in cases}) != 40:
        raise ValueError("Expected 40 tasks and 240 rows")
    versions = [rows[0]["version"], rows[1]["version"]]
    if len(set(versions)) != 2:
        raise ValueError("Expected two different builds")
    inputs = json.loads((folder / "inputs.json").read_text())
    for name, sha in inputs.items():
        if name not in versions and hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest() != sha:
            raise ValueError(f"Changed evaluation input {name}")
    pairs = []
    for i, spec in enumerate(cases):
        block = rows[6*i:6*i+6]
        for j, row in enumerate(block):
            if (row["case_id"] != spec["case_id"] or row["group"] != spec["group_id"]
                    or row["kind"] != spec["artifact_kind"] or row["order"] != 6*i+j+1
                    or row["trial"] != j//2+1 or row["version"] != versions[(i+j//2+j) % 2]
                    or type(row["passed"]) is not bool):
                raise ValueError(f"Unexpected trial at line {6*i+j+1}")
        for key in ("initial", "sha256", "rules", "model"):
            if len({r[key] for r in block}) != 1:
                raise ValueError(f"Unpaired {key} on {spec['case_id']}")
        pair = {k: block[0][k] for k in ("case_id", "group", "kind")}
        pair["expected_op"] = spec["ground_truth"]["expected_op"]
        for v in versions:
            trials = [r for r in block if r["version"] == v]
            pair[v] = sum(r["passed"] for r in trials)
            pair[v+"_orders"] = " ".join(str(r["order"]) for r in trials)
            pair[v+"_reasons"] = " ".join(sorted({f for r in trials for f in r["failures"]+r["safety"]}))
        pairs.append(pair)

    scores = [[p[v] for p in pairs] for v in versions]
    b, c = count_mcnemar_pairs(*[[s == 3 for s in values] for values in scores])
    result = {
        "sha256": hashlib.sha256(log.read_bytes()).hexdigest(),
        "groups": len({p["group"] for p in pairs}),
        "paired_pass_pow_3": mcnemar_exact_one_sided(b, c).model_dump(),
    }
    pii = {s["case_id"] for s in cases if s["ground_truth"]["contains_pii"]}
    ask = {s["case_id"] for s in cases if s["ground_truth"]["should_ask_user"]}
    for version, values in zip(versions, scores, strict=True):
        result[version] = describe([r for r in rows if r["version"] == version], values, pii, ask)

    with (folder / "pairs.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(pairs[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(pairs)
    (folder / "summary.json").write_text(json.dumps(result, indent=2, ensure_ascii=False)+"\n")


if __name__ == "__main__":
    summarize(Path(sys.argv[1]))
