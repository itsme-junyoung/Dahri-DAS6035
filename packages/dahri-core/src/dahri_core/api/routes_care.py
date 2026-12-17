"""Authenticated, proposal-bound Mac care decisions."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict

from dahri_core.api.app import require_auth
from dahri_core.care.service import MacCare
from dahri_core.care.types import (
    CareBoard,
    CareHistory,
    CareItem,
    CareRule,
    Days,
    Mode,
    NamingOrder,
)
from dahri_core.errors import ToctouAnchorDriftError

router = APIRouter(prefix="/api/v1/care", tags=["care"], dependencies=[Depends(require_auth)])


class CareDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["accept", "skip"]
    selected_keys: list[str] | None = None
    thread_id: str | None = None
    reading_id: str | None = None


class CareRevision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    order: NamingOrder
    remember: bool


class CareRepeat(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    days: Days
    mode: Mode


def get_care(request: Request) -> MacCare:
    service: MacCare = request.app.state.care
    return service


Service = Annotated[MacCare, Depends(get_care)]


@router.get("")
def care_board(service: Service) -> CareBoard:
    return service.board()


@router.get("/history")
def care_history(service: Service, before: str | None = None) -> CareHistory:
    return service.history(before)


@router.post("/check")
async def check_care(service: Service) -> CareBoard:
    await service.check()
    return service.board()


@router.get("/items/{item_id}")
async def read_care_item(
    item_id: str,
    service: Service,
    thread_id: str | None = None,
    reading_id: str | None = None,
) -> CareItem:
    if reading_id is not None and not service.state.verify_reading_proposal(
        thread_id=thread_id, reading_id=reading_id, item_id=item_id
    ):
        raise ToctouAnchorDriftError(
            "저장 공간 확인 결과와 선택한 항목이 일치하지 않아요. 다시 확인해 주세요."
        )
    item = await service.read_detail(item_id)
    if thread_id is not None:
        service.state.remember_thread_care(thread_id, item.id, reading_id=reading_id)
    return item


@router.post("/items/{item_id}/revise")
async def revise_care(item_id: str, body: CareRevision, service: Service) -> CareItem:
    return await service.revise(item_id, order=body.order, remember=body.remember)


@router.post("/items/{item_id}/decide")
async def decide_care(item_id: str, body: CareDecision, service: Service) -> CareItem:
    if body.reading_id is not None and not service.state.verify_reading_proposal(
        thread_id=body.thread_id, reading_id=body.reading_id, item_id=item_id
    ):
        raise ToctouAnchorDriftError(
            "저장 공간 확인 결과와 승인 대상이 일치하지 않아요. 다시 확인해 주세요."
        )
    result = await service.decide(
        item_id, accept=body.decision == "accept", selected_keys=body.selected_keys
    )
    if body.thread_id is not None:
        service.state.remember_thread_care(body.thread_id, result.id, reading_id=body.reading_id)
    return result


@router.post("/items/{item_id}/repeat")
def repeat_care(item_id: str, body: CareRepeat, service: Service) -> CareRule:
    return service.repeat(item_id, body.days, body.mode)


@router.delete("/rules/{rule_id}", status_code=204)
def stop_care(rule_id: str, service: Service) -> None:
    service.stop(rule_id)
