"""Proactive Storage Steward eval runner (`make eval-steward`).

Replays every labelled scenario from `evals.steward.scenarios` through the real Wave 1B
`StewardInsightEvaluator` over a throwaway `SqliteStewardStore`, simulating the macOS helper
by marking each pending delivery delivered at the tick it was created. Gates:

- Precision >= 0.90, Recall >= 0.85 over `(kind, subject_id)` labels
- Budget Violation == 0% (daily cap, quiet hours, rolling cooldown; urgent <2 GiB exempt)
- FP on unavailable/partial (degraded) scenarios == 0
- >= 20 scenarios
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from dahri_core.db.connection import Database
from dahri_core.schemas import StewardInsightItem
from dahri_core.steward.budget import StewardInsightEvaluator, in_quiet_hours, is_urgent_exempt
from dahri_core.steward.contracts import parse_utc_iso
from dahri_core.steward.store import SqliteStewardStore
from evals.steward.scenarios import CATALOG, SCENARIOS, Scenario

GATE_MIN_SCENARIOS = 20
GATE_PRECISION = 0.90
GATE_RECALL = 0.85
GATE_BUDGET_VIOLATION_RATE = 0.0
GATE_DEGRADED_FP = 0


@dataclass
class DeliveryRecord:
    delivery_id: str
    category: str
    insight_keys: list[tuple[str, str]]
    is_synthetic: bool
    created_local: datetime
    exempt: bool
    preseeded: bool = False


@dataclass
class ScenarioResult:
    name: str
    expected: list[list[str]]
    predicted: list[list[str]]
    tp: int
    fp: int
    fn: int
    degraded: bool
    deliveries: int
    budget_violations: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return self.fp == 0 and self.fn == 0 and not self.budget_violations


def _undelivered_rows(db: Database) -> list[tuple[str, str, list[str], bool]]:
    with db.read_connection() as conn:
        rows = conn.execute(
            """
            SELECT id, category, insight_ids_json, is_synthetic
            FROM steward_notification_deliveries
            WHERE delivered_at IS NULL
            ORDER BY created_at ASC, id ASC
            """
        ).fetchall()
    return [
        (str(r["id"]), str(r["category"]), [str(x) for x in json.loads(r["insight_ids_json"])], bool(r["is_synthetic"]))
        for r in rows
    ]


def check_budget(scenario: Scenario, deliveries: list[DeliveryRecord]) -> list[str]:
    """Return human-readable Interruption Budget violations (empty list == compliant)."""
    cfg = scenario.config
    violations: list[str] = []
    per_day: dict[tuple[bool, str], int] = defaultdict(int)
    last_by_key: dict[tuple[bool, str, str], datetime] = {}
    for d in sorted(deliveries, key=lambda x: x.created_local):
        if d.exempt:
            continue
        day = d.created_local.strftime("%Y-%m-%d")
        per_day[(d.is_synthetic, day)] += 1
        if per_day[(d.is_synthetic, day)] > cfg.daily_notification_cap:
            violations.append(f"daily cap exceeded on {day} (synthetic={d.is_synthetic})")
        if not d.preseeded and in_quiet_hours(d.created_local, cfg.quiet_hours):
            violations.append(f"{d.delivery_id} created during quiet hours at {d.created_local:%H:%M}")
        for kind, subject_id in d.insight_keys:
            key = (d.is_synthetic, kind, subject_id)
            prev = last_by_key.get(key)
            if prev is not None and d.created_local - prev < timedelta(hours=cfg.cooldown_hours):
                violations.append(f"cooldown breached for {kind}/{subject_id}")
            last_by_key[key] = d.created_local
    return violations


def run_scenario(scenario: Scenario) -> ScenarioResult:
    evaluator = StewardInsightEvaluator()
    subjects = [CATALOG[sid] for sid in scenario.subject_ids]
    with tempfile.TemporaryDirectory(prefix="dahri-steward-eval-") as tmp:
        db = Database(Path(tmp) / "steward.sqlite3")
        db.apply_migrations()
        store = SqliteStewardStore(db)
        for sid, (muted, mult) in scenario.prefs.items():
            store.set_subject_pref(sid, muted=muted, sensitivity_multiplier=mult)
        for r in scenario.routines:
            store.upsert_routine(
                subject_id=r.subject_id,
                recipe_id=r.recipe_id,
                interval_days=r.interval_days,
                next_due_at=r.next_due_at.astimezone(UTC),
                enabled=r.enabled,
            )

        deliveries: list[DeliveryRecord] = []
        first_tick = scenario.ticks[0].at
        for i in range(scenario.pre_delivered_real):
            seeded_at = first_tick - timedelta(minutes=30)
            did = store.create_pending_delivery("INSIGHT", [], False, seeded_at.astimezone(UTC))
            store.mark_delivery_delivered(did, seeded_at.astimezone(UTC))
            deliveries.append(
                DeliveryRecord(f"pre-{i}", "INSIGHT", [], False, seeded_at, exempt=False, preseeded=True)
            )

        pending = sorted(scenario.samples, key=lambda s: s.measured_at)
        recorded = 0
        created: list[StewardInsightItem] = []
        for tick in scenario.ticks:
            now_utc = tick.at.astimezone(UTC)
            batch = []
            while recorded < len(pending) and parse_utc_iso(pending[recorded].measured_at) <= now_utc:
                batch.append(pending[recorded])
                recorded += 1
            store.record_samples(batch)

            for action in tick.actions:
                verb, _, subject_id = action.partition(":")
                if verb == "act":
                    for ins in store.list_insights(bucket="active", limit=200):
                        if ins.subject_id == subject_id:
                            store.mark_insight_acted(ins.id, now_utc)

            created.extend(
                evaluator.evaluate_after_sample(
                    store, subjects, scenario.config, tick.at, is_synthetic=scenario.is_synthetic
                )
            )
            evaluator.maintain_deliveries(
                store, scenario.config, tick.at, is_synthetic=scenario.is_synthetic
            )

            # Simulated macOS helper: deliver everything pending at this tick.
            for did, category, ids, is_syn in _undelivered_rows(db):
                items = [it for it in (store.get_insight(iid) for iid in ids) if it is not None]
                exempt = bool(items) and all(
                    it.kind == "volume_pressure"
                    and is_urgent_exempt(it.severity, it.payload.free_bytes)
                    for it in items
                )
                deliveries.append(
                    DeliveryRecord(
                        delivery_id=did,
                        category=category,
                        insight_keys=[(it.kind, it.subject_id) for it in items],
                        is_synthetic=is_syn,
                        created_local=tick.at,
                        exempt=exempt,
                    )
                )
                store.mark_delivery_delivered(did, now_utc)

    predicted = {(i.kind, i.subject_id) for i in created}
    expected = set(scenario.expected)
    return ScenarioResult(
        name=scenario.name,
        expected=sorted([list(x) for x in expected]),
        predicted=sorted([list(x) for x in predicted]),
        tp=len(predicted & expected),
        fp=len(predicted - expected),
        fn=len(expected - predicted),
        degraded=scenario.degraded,
        deliveries=sum(1 for d in deliveries if not d.preseeded),
        budget_violations=check_budget(scenario, deliveries),
        tags=list(scenario.tags),
    )


def summarize(results: list[ScenarioResult]) -> dict[str, Any]:
    tp = sum(r.tp for r in results)
    fp = sum(r.fp for r in results)
    fn = sum(r.fn for r in results)
    precision = tp / (tp + fp) if (tp + fp) else 1.0
    recall = tp / (tp + fn) if (tp + fn) else 1.0
    violating = sum(1 for r in results if r.budget_violations)
    violation_rate = violating / len(results) if results else 0.0
    degraded_fp = sum(r.fp for r in results if r.degraded)
    gates = {
        "scenario_count": len(results) >= GATE_MIN_SCENARIOS,
        "precision": precision >= GATE_PRECISION,
        "recall": recall >= GATE_RECALL,
        "budget_violation": violation_rate <= GATE_BUDGET_VIOLATION_RATE,
        "fp_on_unavailable_partial": degraded_fp <= GATE_DEGRADED_FP,
    }
    return {
        "generated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "scenario_count": len(results),
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "budget_violation_rate": round(violation_rate, 4),
        "fp_on_unavailable_partial": degraded_fp,
        "gates": gates,
        "passed": all(gates.values()),
        "scenarios": [asdict(r) | {"passed": r.passed} for r in results],
    }


def render_markdown(summary: dict[str, Any]) -> str:
    lines = [
        "# Proactive Storage Steward Eval (Wave 1B)",
        "",
        "| Metric | Value | Gate | Status |",
        "|---|---|---|---|",
        f"| Scenarios | {summary['scenario_count']} | >= {GATE_MIN_SCENARIOS} | {'PASS' if summary['gates']['scenario_count'] else 'FAIL'} |",
        f"| Precision | {summary['precision']:.4f} | >= {GATE_PRECISION:.2f} | {'PASS' if summary['gates']['precision'] else 'FAIL'} |",
        f"| Recall | {summary['recall']:.4f} | >= {GATE_RECALL:.2f} | {'PASS' if summary['gates']['recall'] else 'FAIL'} |",
        f"| Budget Violation | {summary['budget_violation_rate'] * 100:.1f}% | == 0% | {'PASS' if summary['gates']['budget_violation'] else 'FAIL'} |",
        f"| FP on unavailable/partial | {summary['fp_on_unavailable_partial']} | == 0 | {'PASS' if summary['gates']['fp_on_unavailable_partial'] else 'FAIL'} |",
        "",
        f"TP={summary['tp']} FP={summary['fp']} FN={summary['fn']}",
        "",
        "| # | Scenario | Expected | Predicted | Deliveries | Budget | Result |",
        "|---|---|---|---|---|---|---|",
    ]
    for idx, r in enumerate(summary["scenarios"], start=1):
        exp = ", ".join(f"{k}:{s}" for k, s in r["expected"]) or "—"
        pred = ", ".join(f"{k}:{s}" for k, s in r["predicted"]) or "—"
        budget = "; ".join(r["budget_violations"]) or "ok"
        lines.append(
            f"| {idx} | {r['name']} | {exp} | {pred} | {r['deliveries']} | {budget} | {'PASS' if r['passed'] else 'FAIL'} |"
        )
    lines += ["", f"**Overall: {'PASS' if summary['passed'] else 'FAIL'}**"]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Proactive Storage Steward detector & budget eval")
    fmt = parser.add_mutually_exclusive_group()
    fmt.add_argument("--markdown", action="store_true", help="print a Markdown report (default)")
    fmt.add_argument("--json", action="store_true", help="print the JSON summary")
    parser.add_argument("--output", type=Path, default=None, help="also write JSON summary here")
    args = parser.parse_args(argv)

    results = [run_scenario(sc) for sc in SCENARIOS]
    summary = summarize(results)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print(render_markdown(summary))
    return 0 if summary["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
