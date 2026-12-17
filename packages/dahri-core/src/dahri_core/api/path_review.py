"""Expose the ledger's destinations alongside the plan shown for approval."""

from typing import Any

from dahri_core.ledger.wal_ledger import TransactionalLedger, path_hash
from dahri_core.schemas import ActionBatchPlan


def add_path_review(
    payload: dict[str, Any], plan: ActionBatchPlan, ledger: TransactionalLedger,
) -> None:
    paths = ledger.intended_paths(payload["batch_id"], plan)
    for action, path in zip(payload["plan"]["actions"], paths, strict=True):
        action["intended_path"] = path
    payload["path_hash"] = path_hash(plan, paths)
