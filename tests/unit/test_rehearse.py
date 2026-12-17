"""The rehearsal must observe a product decision before grading it."""

import sys
from pathlib import Path

_REPO_ROOT = str(Path(__file__).resolve().parents[2])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from evals.rehearse import collision_denied, offered_answer  # noqa: E402


def test_collision_needs_exact_denial_and_untouched_workspace() -> None:
    body = {
        "code": "E_POLICY_DENIED",
        "details": {"denial_codes": ["E_POLICY_DENIED", "E_PATH_COLLISION"]},
    }
    assert collision_denied(403, body, unchanged=True, pending=0)
    for codes in (["E_POLICY_DENIED"], ["E_PATH_COLLISION"], ["E_POLICY_DENIED", "E_SACRED_FENCE"]):
        unexpected = {"code": "E_POLICY_DENIED", "details": {"denial_codes": codes}}
        assert not collision_denied(403, unexpected, unchanged=True, pending=0)
    assert not collision_denied(500, body, unchanged=True, pending=0)
    assert not collision_denied(403, {"code": "E_POLICY_DENIED"}, unchanged=True, pending=0)
    assert not collision_denied(403, body, unchanged=False, pending=0)
    assert not collision_denied(403, body, unchanged=True, pending=1)


def test_answer_must_be_a_displayed_option() -> None:
    options = ["프로젝트 (Projects)", "태그만 붙이기 (위치 그대로)"]
    assert offered_answer("Projects로 이동", options) == ("projects", options[0])
    assert offered_answer("Archive로 이동", options) is None
