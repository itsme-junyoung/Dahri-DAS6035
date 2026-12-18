"""Read-only conversation engine, NLU routing, CaMeL proposal grounding, and provider failover."""

from __future__ import annotations

import asyncio
import inspect
import re
import sqlite3
from collections.abc import Callable
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, Field, StringConstraints

from dahri_core.adapters.local_qwen_inference import LocalQwenInferenceAdapter
from dahri_core.api.conversation_search import keyword_hits, match_reason, search_terms
from dahri_core.api.device_readings import (
    DeviceReading,
    explanations,
    read_memory,
    read_status,
    read_storage,
)
from dahri_core.care import projects
from dahri_core.care.types import CareItem
from dahri_core.config import ChatProvider, update_chat_provider
from dahri_core.errors import (
    BatchAlreadyCommittingError,
    DahriError,
    LocalInferenceUnavailableError,
    ValidationDahriError,
)
from dahri_core.index.korean_tokens import normalize_nfc
from dahri_core.ledger.timeline import query_ledger_timeline
from dahri_core.models.manager import ModelPullState, ollama_chat_spec
from dahri_core.models.optional_chat import CHAT_MODEL
from dahri_core.schemas import (
    LedgerTimelineItem,
    ModelProfileSpec,
    PersonalReviewItem,
    QuarantineEffect,
    RecallHit,
    StewardInsightItem,
)
from dahri_core.steward.copy_ko import format_bytes_ko
from dahri_core.steward.screenshot_habits import screenshot_habits

Identifier = Annotated[str, StringConstraints(min_length=1, max_length=128)]


class ConversationTurn(BaseModel):
    role: Literal["user", "assistant"]
    text: str = Field(max_length=4000)


class ConversationRequest(BaseModel):
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    thread_id: Identifier = "chat:home"
    reading_id: Identifier | None = None
    care_item_id: Identifier | None = None
    history: list[ConversationTurn] | None = Field(default=None, max_length=24)
    insight_id: Identifier | None = None
    batch_id: Identifier | None = None
    displayed_keys: list[Identifier] | None = Field(default=None, max_length=20)
    selected_keys: list[Identifier] | None = Field(default=None, max_length=20)
    destination: Identifier | None = None
    file_id: Identifier | None = None


class ConversationHit(BaseModel):
    file_id: str
    basename_nfc: str
    path: str


class ConversationResponse(BaseModel):
    kind: Literal["reply", "search", "review", "selection", "settings", "snooze", "unavailable"]
    text: str
    hits: list[ConversationHit] = Field(default_factory=list)
    selected_keys: list[str] | None = None
    keep_original_name: bool | None = None
    reading: DeviceReading | None = None
    proposal_id: str | None = None
    explained_by: Literal["model", "app"] | None = None
    follow_up: Literal["device", "status", "storage", "memory", "files"] | None = None


class ProviderChoice(BaseModel):
    provider: ChatProvider


class ChatStatus(ProviderChoice):
    apple: str
    configured: bool
    pinned: bool
    model: str
    profile_model: str
    pack_installed: bool
    pack_model: str
    ollama_url: str
    pull: ModelPullState | None


@runtime_checkable
class ConversationModel(Protocol):
    async def converse(
        self,
        message: str,
        *,
        history: list[dict[str, str]],
        proposal_context: str | None = None,
    ) -> str: ...


# These commands are recognized only in the current user turn. No model output, past
# messages, or file data can select items, open a screen or authorize a snooze.
_STORAGE_RE = re.compile(
    r"(?:내|이)?(?:맥|mac)?의?(?:남은|여유)?(?:저장공간|디스크용량|디스크공간|용량)(?:[이은을도]|부터)?"
    r"(?:얼마나?|상태)?(?:확인해?|보기|봐|알려|보여|남았|남아|남은지|남았는지)?"
    r"(?:있어|어|나요|야|줘|주세요)?",
    re.I,
)
_MEMORY_RE = re.compile(
    r"(?:내|이)?(?:맥|mac)?의?(?:메모리|램|ram)(?:상태|사용량|여유|압력)?(?:부터|도|를|을)?"
    r"(?:확인해?|보기|봐|알려|보여)?(?:줘|주세요)?",
    re.I,
)
_SPACE_GOAL_RE = re.compile(
    r"(?:내|이)?(?:맥|mac)?의?(?:디스크)?(?:남은|여유)?(?:저장공간|디스크용량|디스크공간|여유공간|용량|공간|디스크)"
    r"[이은는을를도]?(?:좀|더|많이)?(?:확보|늘려|늘리|비워|비우|줄여|부족|모자라|꽉찼|없어)"
    r"(?:해|하고싶|고싶)?(?:야|어|어요|나요|줘|주세요|줄래|줄래요)?",
    re.I,
)
_DEVICE_RE = re.compile(
    r"(?:내|이)?(?:맥|mac)?[이을좀]?(?:느려졌어|느려|최적화|청소|정리좀)(?:해|해줘|해주세요)?",
    re.I,
)
_STATUS_RE = re.compile(
    r"(?:(?:내|이)?(?:맥|mac|시스템)[이의]?)?"
    r"(?:전체상태|상태점검|맥상태|시스템상태|병목(?:원인|상태)?|버벅(?:임|여|거려|거림)?|발열(?:상태)?|좀비(?:프로세스)?|cpu(?:사용량|상태|과부하)?)"
    r"(?:부터|도|을|를|이|가)?(?:어때|어때요|괜찮아|괜찮나요|확인해?|점검해?|보기|봐|알려|보여|체크해?)?"
    r"(?:하기|해|해줘|해주세요|줘|주세요|줄래|줄래요)?"
    r"|왜(?:이리|이렇게)?(?:버벅(?:여|거려)?|발열이심해|뜨거워)",
    re.I,
)
_CARE_APPROVE_RE = re.compile(
    r"(?:응|그래|좋아|네|예|알겠어|알았어|해줘|해주세요|해줄래|해줄래요|"
    r"(?:응|그래|좋아|네)[,，]?(?:임시보관|비워|비우|정리|옮겨|해)(?:해)?(?:줘|주세요|줄래|줄래요)?|"
    r"(?:그거|이거|캐시|빌드캐시)?(?:만|을|를)?(?:임시보관해?|비워|비우|정리해?|옮겨)(?:줘|주세요|줄래|줄래요)?)",
    re.I,
)
_CARE_WHY_SAFE_RE = re.compile(
    r"(?:왜)?(?:이거|이걸|이것|그거|그걸|캐시|빌드캐시)?(?:은|는|을|를)?"
    r"(?:(?:정리|임시보관|보관|비우기)(?:해도|해줘도)|옮겨도|비워도)(?:돼|되나|되나요|괜찮아|괜찮나요)"
    r"|(?:이거|이걸|이것|그거|그걸|캐시|빌드캐시)?(?:안전해|안전한가|안전하나요|되돌릴수있어|복원할수있어|복원돼|복원되나요|복원대기함)",
    re.I,
)
_CACHE_QUESTION_RE = re.compile(
    r"(?:이)?빌드(?:캐시|케시)(?:가|는|란|를|을)?"
    r"(?:(?:뭐|무엇).*|(?:비우면|지우면|삭제하면|정리하면)(?:어떻게|무슨|어떤|느려).*)"
)
_CACHE_PREFIX = r"(?:(?:이)?(?:빌드)?캐시[가도는]?)?"
_CACHE_GROWTH_RE = re.compile(_CACHE_PREFIX + r"얼마나늘었어(?:요)?")
_CACHE_REPEAT_RE = re.compile(
    _CACHE_PREFIX + r"(?:지난번(?:에도?)?)?(?:금방)?(?:또|다시)쌓였어(?:요)?"
    r"|(?:그럼)?왜그대로두는게좋아(?:요)?"
)
_CACHE_RESELECT = "확인할 빌드 캐시 제안을 다시 열어 주세요."
_CACHE_IMPACT = (
    "빌드 캐시는 다음 빌드에서 같은 작업을 반복하지 않도록 저장해 둔 파일이에요. "
    "비우면 다음 빌드가 느려질 수 있고, 패키지를 다시 설치해야 할 수도 있어요. "
    "따리가 프로젝트 캐시를 정리하면 파일은 복원 대기함으로 옮겨져요. 대기함을 비우기 전까지는 디스크에 남아요."
)
_CARE_BUILD_IMPACT_RE = re.compile(
    r".*(?:다음빌드|다시빌드|재빌드|빌드에영향|빌드할(?:때|때영향)|빌드시간|빌드가느려).*",
    re.I,
)
_SNOOZE_RE = re.compile(
    r"(?:(?:이|현재|지금)(?:소식|제안|알림)(?:은|는|을|를)?)?"
    r"(?:내일(?:다시)?알려(?:줘|주세요)|(?:하루|24시간|내일까지)만?(?:미뤄|미루기|보류해?)(?:줘|주세요)?)"
)
_REVIEW_RE = re.compile(
    r"(?:(?:선택한|고른|남은|이)?(?:사진|파일|항목|이거|이것|\d+장)?들?(?:만|을|를)?)"
    r"(?:옮겨|이동해|정리해|검토해?|확인해?|(?:검토|미리보기)(?:열어|보여))(?:줘|주세요|줄래|줄래요)?"
)
_NO_RECEIPT = "이 대화에서는 아직 마친 작업 기록을 찾지 못했어요."
_CLEANUP_EFFECT_RE = re.compile(
    r"(?:아까|지난번|방금|최근|저번)?(?:실제)?"
    r"(?P<target>(?:이|그|선택한)?(?:빌드캐시|캐시|사진|파일|프로젝트|제안|작업))?"
    r"(?:(?P<all>복원대기함)(?:을)?(?:다|전부|전체|모두)?(?:비운후|비우고|비운뒤|비운|비우기|비워서)?"
    r"|정리(?:로|후|하고|한뒤|해서)?)"
    r"(?:(?:실제)?(?:여유공간|저장공간|공간|용량)?[이을]?얼마나(?:늘었|확보했|확보됐|줄었)(?:어|나요|어요)"
    r"|비웠(?:어|어요|나요)|(?:결과|효과)(?:가|를|는)?(?:어땠어|알려줘|보여줘|알려주세요|보여주세요)?)"
)
_RECEIPT_FOLLOWUP_RE = re.compile(
    r"(?:아까|방금)?(?:(?:뭘|무엇을?|어떤(?:폴더|파일)을?)옮겼|(?:원래대로|원래위치로)돌아왔)"
    r"(?:어|어요|나요|니|지|죠|습니까)"
)
_RESULT_RE = re.compile(
    r"(?:아까|방금|조금전)?(?:선택한|고른|승인한|그|이)?"
    r"(?:(?:사진|스크린샷|파일|작업|빌드캐시|캐시|임시보관|복원대기함|폴더|제안)들?[은는을를이가]?)?"
    r"(?:다|전부|모두)?(?:잘|제대로|정상적으로)?"
    r"(?:어떻게(?:됐|되었|되|진행됐|진행되었)|옮겼|옮긴거|옮겨졌|비웠|비워졌|되돌렸|"
    r"(?:이동|정리|복원|처리|임시보관|보관|비우기)(?:했|됐|하였|되었|된거|결과|상태)|"
    r"(?:이동|정리|복원|처리|임시보관|보관|비우기)?완료(?:됐|했)?|끝났|했어|했지|됐어|됐지|결과|상태)"
    r"(?:어|어요|나요|니|지|죠|지요|습니까|는지|나|야|맞아|맞지|맞나요)?(?:확인해|알려|보여)?(?:줘|주세요)?"
)
COMPLETION_CLAIM_RE = re.compile(
    r"옮겼|옮겨졌|비웠|비워졌|되돌렸|돌려놓았|"
    r"(?:이동|정리|복원|처리|변경|삭제|저장|비우(?:기)?)(?:을|를|이|가)?(?:했|됐|하였|되었|완료|성공|끝)|"
    r"복원대기함(?:으로|에)?(?:옮겼|이동했|보냈|넣었|들어갔)|"
    r"완료(?:했|됐|되었|하였)|(?:다|모두|전부)했(?:어|습)"
)
_FILE_QUESTION_RE = re.compile(
    r"(?:왜(?:이|그)?(?:자료|파일|결과).*|(?:이|그)?(?:자료|파일|결과)(?:는|가|의)?(?:어디|이유|근거).*)"
)
_WHY_RE = re.compile(
    r"왜(?:요|그래|그런거야|그런데|정상이야|정상이지|주의야|위험해|괜찮아|느려|그렇게생각해)?"
    r"|(?:많이쓰는데|메모리를많이쓰는데|사용량이높은데)왜(?:정상이야|정상이지|괜찮아)"
    r"|(?:이유|근거)(?:알려줘)?|무슨뜻이야|그게무슨뜻이야|설명해줘"
)
_COUNT_WORDS = {"한": 1, "두": 2, "세": 3, "네": 4, "다섯": 5, "여섯": 6}
_ORDINALS = {"첫": 1, "둘": 2, "셋": 3, "넷": 4, **_COUNT_WORDS}
_ORDINAL = r"(?:(첫|두|둘|세|셋|네|넷|다섯|여섯)(?:번)?째|([0-9]{1,2})번(?:째)?)"
_ORDINAL_RE = re.compile(r"(?<![0-9])" + _ORDINAL)
_NUMBERED_RE = re.compile(
    _ORDINAL + r"(?:사진)?만(?:선택해?|남겨)?(?:줘|주세요)?"
    r"(?:[,，]?(?P<keep>(?:원래)?(?:파일)?이름(?:은|을)?(?:그대로|유지해?)(?:줘|주세요)?))?"
)
_RECENT_RE = re.compile(
    r"(?:가장)?(?:최근|최신)(?:에찍은)?(\d{1,2}|한|두|세|네|다섯|여섯)(?:장|개)[은는을를만]?"
    r"(빼|제외해?|남겨|선택해?)(?:줘|주세요|줄래|줄래요)?"
)
_SELECT_ALL_RE = re.compile(r"(?:(?:전부|모두|전체|다)(?:다시)?선택해?)(?:줘|주세요)?")
_CLEAR_RE = re.compile(r"(?:(?:전부|모두|전체|다)?선택해제해?|(?:전부|모두|전체|다)빼)(?:줘|주세요)?")
_SHELL_CMD_RE = re.compile(r"(?:^|\s)(?:sudo|rm|diskutil)\s")

_FACT_STRIP_RE = re.compile(r"[\x00-\x1f\x7f<>]+")
_PROPOSAL_CONTEXT_MAX = 600
_EVIDENCE_FIRST = "관측 근거를 먼저 설명해요."
_EFFECT_FIRST = "복원 대기함의 영향을 먼저 설명해요."
_SPACE_CHANGE_RE = re.compile(
    r"(?:그럼|그러면)?(?:지금|이제)?(?:여유|저장)공간[도가이은]?(?:얼마나)?늘었(?:어|어요|나요|지)"
)
_PROJECT_EFFECT = (
    "승인한 파일을 같은 디스크의 복원 대기함으로 옮기면 원래 위치로 되돌릴 수 있지만 여유 공간이 바로 늘지는 않아요. "
    "대기함을 비우면 파일이 영구 삭제되어 따리로 복원할 수 없고, 실제 여유 공간 변화는 전후 측정으로 확인해요."
)
_OFFLINE_MODEL_HINT = "설정 → AI 모델에서 로컬 모델을 켜면 더 자세히 답해 드릴 수 있어요."


def compact_message(message: str) -> str:
    """Normalize NFC and strip whitespace/trailing sentence punctuation for deterministic NLU."""
    return "".join(normalize_nfc(message).split()).rstrip("!?.。")


_PROJECT_QUESTIONS = {
    compact_message(question): question
    for question in ("왜?", "설명해 줘", "어떤 근거로 이 제안을 했어?", "이 제안에서 뭘 먼저 봐야 해?")
}


def _reply(text: str) -> ConversationResponse:
    return ConversationResponse(kind="reply", text=text)


def _cleanup_effect_text(effect: QuarantineEffect | None) -> str:
    if effect is None:
        return "현재 확인할 수 있는 복원 대기함 비우기 기록이 없어요. 대기함으로 옮긴 파일은 디스크에 남아 있어요."
    when = effect.finished_at.astimezone().strftime("%m월 %d일 %H:%M")
    summary = f"{when} · 복원 대기함 전체 비우기 결과예요. "
    if effect.purged_item_count:
        size = format_bytes_ko(effect.purged_bytes, iec=True)
        summary += f"항목 {effect.purged_item_count}개({size})를 지웠어요. "
    if effect.failed_item_count:
        summary += f"{effect.failed_item_count}개는 삭제를 확인하지 못했어요. 작업 기록을 확인해 주세요. "
    delta = effect.delta_bytes
    if delta is None:
        return summary + "작업 전후의 여유 공간 변화는 확인할 수 없어요."
    if delta == 0:
        return summary + "작업 전후에 측정한 디스크 여유 공간은 변화가 없었어요."
    amount = format_bytes_ko(abs(delta), iec=True)
    direction = "늘었어요" if delta > 0 else "줄었어요"
    return summary + (
        f"그사이 디스크 여유 공간은 {amount} {direction}. 다른 앱의 사용량도 이 수치에 반영돼요."
    )


def _hits(text: str, rows: list[RecallHit]) -> ConversationResponse:
    return ConversationResponse(
        kind="search",
        text=text,
        hits=[
            ConversationHit(file_id=h.file_id, basename_nfc=h.basename_nfc, path=h.path)
            for h in rows
        ],
    )


def _clarify() -> ConversationResponse:
    return ConversationResponse(
        kind="reply",
        follow_up="device",
        text="어떤 결과를 설명할까요? 확인할 항목을 골라 주세요.",
    )


def _busy_unavailable() -> ConversationResponse:
    return ConversationResponse(
        kind="unavailable",
        text="지금 Mac이 바빠서 답변을 잠시 미뤄 둘게요. 파일 검색과 알림 검토는 계속할 수 있어요.",
    )


def _config_changed() -> ConversationResponse:
    return ConversationResponse(kind="unavailable", text="대화 설정이 바뀌었어요. 다시 보내 주세요.")


def _length_unavailable() -> ConversationResponse:
    return ConversationResponse(
        kind="unavailable",
        text="질문이 조금 길어요. 두 문장 정도로 짧게 나눠 보내 주세요.",
    )


def _sanitize_fact(value: str, *, max_len: int = 120) -> str:
    cleaned = _FACT_STRIP_RE.sub(" ", normalize_nfc(value))
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:max_len]


def _proposal_facts(lines: list[str]) -> str:
    open_tag = "<proposal_facts>\n"
    close_tag = "\n</proposal_facts>"
    max_body = _PROPOSAL_CONTEXT_MAX - len(open_tag) - len(close_tag)
    body = "\n".join(lines)
    if len(body) > max_body:
        body = body[: max_body - 1].rstrip() + "…"
    return f"{open_tag}{body}{close_tag}"


def _recurrence_summary(experience: projects.ProjectExperience) -> str:
    count = (
        f"{experience.count}개 모두"
        if experience.recurring == experience.count
        else f"{experience.count}개 중 {experience.recurring}개는"
    )
    return (
        f"빌드 캐시 {count} 최근 30일 동안 두 번 이상, "
        "비운 뒤 일주일 안에 이전 용량의 90% 이상이 다시 쌓였어요."
    )


def _last_cleanup_summary(experience: projects.ProjectExperience | None) -> str:
    if not experience:
        return "지난번에 빌드 캐시를 옮긴 뒤의 디스크 사용량은 확인할 수 없어요."
    if not experience.effects:
        return f"빌드 캐시 {experience.count}개의 지난번 이동 후 측정 기록을 확인할 수 없어요."
    if experience.count == 1:
        return projects.effect_text(experience.effects[0])
    measured = len(experience.effects)
    missing = experience.count - measured
    regrown = sum(effect.regrown for effect in experience.effects)
    scope = f"{experience.count}개 중 {measured}개는" if missing else f"{measured}개 모두"
    lines = [f"빌드 캐시 {scope} 지난번에 옮긴 뒤 사용량을 다시 측정했어요."]
    if regrown:
        lines.append(f"그중 {regrown}개는 일주일 안에 이전 용량의 90% 이상이 다시 쌓였어요.")
    else:
        lines.append("측정한 항목 중 일주일 안에 이전 용량의 90% 이상이 다시 쌓인 기록은 없어요.")
    if missing:
        lines.append(f"나머지 {missing}개는 이동 후 측정 기록을 확인할 수 없어요.")
    lines.append("항목별 측정 시각과 용량은 제안의 상세 목록에서 볼 수 있어요.")
    return " ".join(lines)


def _project_evidence(experience: projects.ProjectExperience | None) -> str:
    if not experience:
        return ""
    facts = [experience.growth] if experience.growth else []
    if experience.recurring:
        facts.append(_recurrence_summary(experience))
    return " ".join(facts)


def _project_explanation(evidence: str, choice: str = "") -> ConversationResponse:
    parts = (_PROJECT_EFFECT, evidence) if choice == _EFFECT_FIRST else (evidence, _PROJECT_EFFECT)
    return ConversationResponse(
        kind="reply",
        text=" ".join(parts),
        explained_by="model" if choice in (_EVIDENCE_FIRST, _EFFECT_FIRST) else "app",
    )


def build_proposal_context(
    item: CareItem, experience: projects.ProjectExperience | None = None
) -> str:
    """Build a CaMeL-safe, <=600 char <proposal_facts> block with zero raw OCR."""
    kind_ko = {
        "project": "빌드 캐시 비우기",
        "screenshots": "스크린샷 정리",
        "downloads": "다운로드 파일 정리",
        "files": "파일 정리",
        "installer": "설치 파일 정리",
    }.get(item.kind, "파일 정리")
    status_ko = {
        "pending": "승인 대기 중 (아직 실행하지 않음)",
        "running": "진행 중",
        "done": "완료됨",
        "skipped": "그대로 둠",
        "restored": "원래 위치로 되돌림",
        "review": "확인 필요",
    }.get(item.status, item.status)

    if item.kind == "project":
        return _proposal_facts([
            f"유형: {kind_ko}",
            f"상태: {status_ko}",
            f"대상: {item.count}개",
            _PROJECT_EFFECT,
            _project_evidence(experience) or "증가량과 반복 여부는 확인되지 않았어요. 추측하지 마세요.",
        ])

    lines: list[str] = [
        f"유형: {kind_ko}",
        f"질문: {_sanitize_fact(item.title, max_len=90)}",
    ]
    size_part = (
        f", {format_bytes_ko(item.total_bytes, iec=True)}"
        if item.total_bytes is not None
        else ""
    )
    lines.append(f"대상: {_sanitize_fact(item.label, max_len=70)} ({item.count}개{size_part})")

    if item.kind == "installer":
        lines.append(
            "동작: 설치 파일만 휴지통으로 옮기며 설치된 앱은 그대로 둬요. Finder 휴지통에서 복원할 수 있어요."
        )
    else:
        dest = _sanitize_fact(item.destination or "", max_len=60)
        dest_part = f" ‘{dest}’ 폴더로" if dest else ""
        lines.append(f"동작:{dest_part} 옮기며 원래 위치로 되돌릴 수 있어요.")
        if item.name_example:
            lines.append(f"바뀔 이름 예시: {_sanitize_fact(item.name_example, max_len=70)}")

    safe_details = [
        _sanitize_fact(d, max_len=64)
        for d in (item.details or [])[:4]
        if d and not d.startswith("/")
    ]
    if safe_details:
        lines.append("항목: " + ", ".join(safe_details))
    lines.append(f"상태: {status_ko}")

    return _proposal_facts(lines)


def deterministic_proposal_fallback(item: CareItem) -> str:
    """Offline Korean fact summary when all local models are unavailable."""
    if item.kind == "project":
        name = _sanitize_fact(item.display_project_name, max_len=60)
        size_part = (
            f"({format_bytes_ko(item.total_bytes, iec=True)})"
            if item.total_bytes is not None
            else ""
        )
        summary = (
            f"{name}의 빌드 캐시 {item.count}개{size_part}를 복원 대기함으로 옮겨 비우는 제안이에요. "
            "소스 코드는 건드리지 않으며 실행 후에도 원래 위치로 되돌릴 수 있어요."
        )
    elif item.kind == "installer":
        summary = (
            f"{_sanitize_fact(item.label, max_len=60)}을 휴지통으로 옮기는 제안이에요. "
            "설치된 앱은 그대로 두고 설치 파일만 옮기며 Finder 휴지통에서 복원할 수 있어요."
        )
    else:
        dest = _sanitize_fact(item.destination or "", max_len=60)
        dest_part = f" ‘{dest}’ 폴더로" if dest else ""
        summary = (
            f"{_sanitize_fact(item.label, max_len=60)}을{dest_part} 옮기는 제안이에요. "
            "실행 후에도 원래 위치로 되돌릴 수 있어요."
        )
    return f"{summary}\n{_OFFLINE_MODEL_HINT}"


def finalize_model_answer(
    answer: str, *, config_changed: bool = False
) -> ConversationResponse:
    """Guard free-text model replies against config races, hallucinated receipts, and shell snippets."""
    if config_changed:
        return _config_changed()
    if COMPLETION_CLAIM_RE.search(compact_message(answer)):
        return _reply(_NO_RECEIPT)
    if "```" in answer or _SHELL_CMD_RE.search(answer):
        return ConversationResponse(
            kind="reply",
            follow_up="device",
            text="이 요청은 Mac의 상태를 먼저 확인하고 정리할 항목을 검토해 주세요.",
        )
    return _reply(answer.strip()[:2000])


def _default_probe_factory(
    state: Any,
) -> Callable[[ModelProfileSpec], LocalQwenInferenceAdapter] | None:
    if not isinstance(state.inference, LocalQwenInferenceAdapter):
        return None
    return lambda spec: LocalQwenInferenceAdapter(
        config=state.config,
        spec=spec,
        probe_host=state.platform.probe_host_governor,
        request_timeout_s=30.0,
    )


def _default_eligible_items(state: Any, insight_id: str) -> list[PersonalReviewItem]:
    review = state.steward_service.review_personal(insight_id)
    return [i for i in review.items if i.eligible]


def _default_selection_record(state: Any, insight_id: str, batch_id: str) -> sqlite3.Row | None:
    with state.db.read_connection() as conn:
        row: sqlite3.Row | None = conn.execute(
            """SELECT b.status, json_array_length(b.plan_json, '$.actions') AS photo_count
               FROM action_batches b JOIN steward_insights i ON b.run_id = 'selection:' || i.id
               WHERE b.batch_id = ? AND i.id = ? AND b.approved_by = 'user'
                 AND i.kind = 'personal_suggestion' AND i.is_synthetic = 0
                 AND i.payload_json ->> 'personal_topic' = 'screenshots_pending'""",
            (batch_id, insight_id),
        ).fetchone()
        return row


class _NullBoard:
    items: list[CareItem] = []


class _NullCare:
    def board(self) -> _NullBoard:
        return _NullBoard()

    def get_item(self, item_id: str) -> CareItem | None:
        del item_id
        return None

    def get_project_item(self, item_id: str) -> CareItem | None:
        del item_id
        return None


class ConversationEngine:
    """Deep domain engine for read-only conversation, NLU routing, CaMeL Q&A, and LLM failover."""

    def __init__(
        self,
        state: Any,
        *,
        care: Any | None = None,
        probe_factory_fn: Callable[[Any], Callable[[ModelProfileSpec], Any] | None] | None = None,
        eligible_items_fn: Callable[[Any, str], list[PersonalReviewItem]] | None = None,
        selection_record_fn: Callable[[Any, str, str], sqlite3.Row | None] | None = None,
    ) -> None:
        self.state = state
        self._care = care
        self._probe_factory = probe_factory_fn or _default_probe_factory
        self._eligible_items = eligible_items_fn or _default_eligible_items
        self._selection_record = selection_record_fn or _default_selection_record

    @staticmethod
    def build_proposal_context(
        item: CareItem, experience: projects.ProjectExperience | None = None
    ) -> str:
        return build_proposal_context(item, experience)

    @staticmethod
    def compact_message(text: str) -> str:
        return compact_message(text)

    async def status(self) -> ChatStatus:
        """Check system availability without loading weights or reading the user's files."""
        saved = self.state.config.chat_ollama
        active = self.state.config.conversation_provider
        return ChatStatus(
            apple=await self.state.apple_chat.status(),
            provider=active,
            configured=bool(self.state.config.chat_provider or self.state.config.model_profile),
            pinned=self.state.config.selection_source == "environment",
            profile_model=self.state.inference.active_profile.chat_model,
            model=(
                saved.chat_model
                if active == "ollama" and saved and saved.chat_model
                else self.state.inference.active_profile.chat_model
            ),
            pack_installed=self.state.model_manager.optional_chat(self.state.config).installed,
            pack_model=CHAT_MODEL,
            pull=self.state.model_manager.chat_pull,
            ollama_url=(
                saved.base_url if saved and saved.base_url else self.state.config.ollama_base_url
            ),
        )

    async def _can_prepare(self) -> bool:
        # A live admission check controls model work only. It never replaces a displayed measurement.
        try:
            host = await asyncio.to_thread(self.state.platform.probe_host_governor)
            return (
                host.memory_measured
                and not host.defer_inference
                and host.memory_pressure == "normal"
            )
        except (DahriError, OSError, ValueError):
            return False

    async def _optional_model(self) -> ConversationModel:
        factory = self._probe_factory(self.state)
        if not factory:
            raise LocalInferenceUnavailableError("이 환경에서는 추가 모델을 사용할 수 없어요.")
        model: ConversationModel = factory(
            await self.state.model_manager.optional_chat(self.state.config).spec()
        )
        return model

    async def prepare(self) -> dict[str, bool]:
        before = self.state.config
        if (
            before.conversation_provider == "apple"
            and await self._can_prepare()
            and self.state.config is before
        ):
            try:
                await self.state.apple_chat.prepare()
                return {"requested": True}
            except (DahriError, OSError):
                pass  # Optional. Sending the actual message still works without prewarming.
        return {"requested": False}

    async def select_provider(self, body: ProviderChoice) -> ProviderChoice:
        before = self.state.config
        if before.selection_source == "environment":
            raise ValidationDahriError("환경변수로 모델이 고정되어 있어요.")
        if (
            before.conversation_provider == "local"
            and body.provider == "apple"
            and not (self.state.model_manager.chat_pull and self.state.model_manager.chat_pull.active)
        ):
            pack = self.state.model_manager.optional_chat(before)
            was_running = pack.running is True
            await pack.close()
            if was_running:
                for _ in range(4):
                    if await self._can_prepare():
                        break
                    await asyncio.sleep(0.15)
        if body.provider in ("apple", "local") and not await self._can_prepare():
            raise LocalInferenceUnavailableError(
                "Mac의 메모리와 열 상태를 확인한 뒤 다시 시도해 주세요."
            )
        if body.provider == "apple":
            try:
                answer = await self.state.apple_chat.converse(
                    "Mac에서 파일을 보관하는 곳은 디스크와 메모리 중 어디인가요? 한 단어로 답해 주세요.",
                    history=[],
                )
            except (OSError, TimeoutError, ValueError, LocalInferenceUnavailableError):
                answer = ""
            if answer.strip(" .!\n‘’“”") not in ("디스크", "디스크예요", "디스크입니다"):
                raise LocalInferenceUnavailableError(
                    "Apple 모델의 짧은 한국어 답변을 확인하지 못했어요."
                )
        elif body.provider == "ollama":
            raise ValidationDahriError("Ollama에서 모델 목록과 응답을 다시 확인해 주세요.")
        elif body.provider == "local":
            try:
                model = await self._optional_model()
                reply = await model.converse("‘확인’ 두 글자만 답해 주세요.", history=[])
                if reply.strip(" \n.!\"'‘’“”") != "확인":
                    raise ValueError
            except (OSError, ValueError, TimeoutError, DahriError):
                raise LocalInferenceUnavailableError(
                    "추가 모델의 응답을 확인하지 못했어요. 기존 설정을 유지해요."
                ) from None
        elif body.provider == "profile":
            checked = await self.state.model_manager.verify_connection(
                before,
                make_probe=self._probe_factory(self.state),
                active_spec=self.state.inference.active_profile,
            )
            if not checked.verified:
                raise LocalInferenceUnavailableError(
                    "선택한 로컬 모델에서 응답을 확인하지 못했어요."
                )
        if self.state.config is not before:
            raise BatchAlreadyCommittingError("확인 도중 설정이 바뀌었어요. 다시 시도해 주세요.")
        self.state.apply_config(update_chat_provider(before, body.provider))
        if before.conversation_provider != body.provider:
            self.state.broadcaster.publish(
                "profile_changed",
                run_id="profile",
                data={"chat_provider": body.provider, "initial_setup": before.first_chat_setup},
            )
            if before.conversation_provider == "local" and not (
                self.state.model_manager.chat_pull and self.state.model_manager.chat_pull.active
            ):
                await self.state.model_manager.optional_chat(before).close()
        return body

    def _search(self, query: str) -> ConversationResponse:
        if not query or len(query) > 256:
            return _hits("파일 이름이나 내용에 들어 있는 짧은 검색어를 알려 주세요.", [])
        results = keyword_hits(self.state, query)
        if not results:
            return _hits("연결한 폴더에서 일치하는 자료를 찾지 못했어요. 다른 단어로 찾아보세요.", [])
        return _hits(f"이 Mac에서 자료 {len(results)}개를 찾았어요.", results)

    def _search_reason(self, body: ConversationRequest) -> ConversationResponse | None:
        # A user can tap an earlier hit even after running a different search. Recheck
        # that hit in the permitted index, without trusting an incoming name or path.
        for turn in reversed((body.history or [])[-8:]):
            if turn.role != "user":
                continue
            query = search_terms(turn.text)
            if not query or len(query) > 256 or _FILE_QUESTION_RE.fullmatch(compact_message(turn.text)):
                continue
            results = keyword_hits(self.state, query)
            if body.file_id:
                results = [hit for hit in results if hit.file_id == body.file_id]
                if not results:
                    continue
            if not results:
                break
            if len(results) > 1:
                return _hits("어느 자료인지 검색 결과에서 골라 주세요.", results)
            return _hits(match_reason(results[0], query), results)
        if body.file_id or _FILE_QUESTION_RE.fullmatch(compact_message(body.message)):
            return _hits("이전 결과를 다시 확인할 수 없어요. 자료를 다시 찾아 주세요.", [])
        return None

    def _current_insight(self, body: ConversationRequest) -> StewardInsightItem | None:
        if not body.insight_id:
            return None
        items: list[StewardInsightItem] = self.state.steward_service.list_insights(
            insight_id=body.insight_id
        )
        if not items or items[0].is_synthetic or items[0].status in ("acted", "dismissed"):
            return None
        return items[0]

    def _folder_reason(
        self, selected: list[PersonalReviewItem], destination: str | None
    ) -> ConversationResponse:
        if not selected:
            return _reply("아직 선택한 사진이 없어요. 검토에서 사진을 먼저 골라 주세요.")
        if destination and destination not in self.state.config.canonical_destinations:
            return _reply("등록된 폴더를 다시 확인해 주세요. 선택한 사진은 그대로예요.")
        hints = screenshot_habits(self.state.db, self.state.config)
        by_action = {(h.plan_id, h.action_id): h.destination_root_id for h in hints.suggestions}
        roots = {
            by_action.get((row.plan_id, row.action_id)) if row.plan_id and row.action_id else None
            for row in selected
        }
        if len(roots) == 1 and None not in roots:
            root = roots.pop()
            if root is not None and destination in (None, root):
                default = "현재 위치는 각 사진의 분류 계획을 따라요. " if not destination else ""
                return _reply(
                    f"{default}지난 30일 중 같은 원본 폴더에서 이동을 승인한 최근 세 날짜에 "
                    f"모두 ‘{self.state.config.canonical_destinations[root].name}’으로 옮겼어요. "
                    "추천은 이 상위 폴더까지예요."
                )
        if destination:
            return _reply(
                "검토에서 직접 고른 폴더예요. 같은 폴더를 추천할 만한 정리 기록은 찾지 못했어요."
            )
        return _reply("처음 정리를 제안할 때 지정한 폴더예요. 검토에서 옮길 곳을 바꿀 수 있어요.")

    def _selection(self, body: ConversationRequest, command: str) -> ConversationResponse:
        card = self._current_insight(body)
        if card is None or card.payload.personal_topic != "screenshots_pending":
            return _reply("스크린샷 분류 알림을 열고 사진을 골라 주세요.")
        rows = self._eligible_items(self.state, card.id)
        all_keys = [row.key for row in rows]
        keys = all_keys if body.selected_keys is None else body.selected_keys
        if (
            body.file_id
            or not all_keys
            or (body.displayed_keys is not None and body.displayed_keys != all_keys)
            or len(set(keys)) != len(keys)
            or not set(keys).issubset(all_keys)
        ):
            return _reply("현재 선택을 다시 확인할 수 없어요. 검토에서 사진을 확인해 주세요.")
        selected = [row for row in rows if row.key in keys]
        if numbered := _NUMBERED_RE.fullmatch(command):
            number = int(numbered[2]) if numbered[2] else _ORDINALS[numbered[1]]
            if not body.displayed_keys or not 1 <= number <= len(all_keys):
                return _reply("사진 검토에서 현재 번호를 확인한 뒤 다시 골라 주세요.")
            key = all_keys[number - 1]
            if key not in keys:
                return _reply("선택에서 뺀 사진이에요. 검토에서 직접 다시 골라 주세요.")
            keep = bool(numbered["keep"])
            return ConversationResponse(
                kind="selection",
                selected_keys=[key],
                keep_original_name=True if keep else None,
                text=f"{number}번 사진만 골랐어요. "
                + ("원래 이름을 유지해요. " if keep else "")
                + "아직 옮기지 않았어요.",
            )
        if _SELECT_ALL_RE.fullmatch(command):
            updated = all_keys
        elif _CLEAR_RE.fullmatch(command):
            updated = []
        elif recent := _RECENT_RE.fullmatch(command):
            count = int(recent[1]) if recent[1].isdigit() else _COUNT_WORDS[recent[1]]
            if not 1 <= count <= len(selected):
                return _reply(f"현재 {len(selected)}장을 선택했어요. 장수를 다시 확인해 주세요.")
            dated: list[tuple[datetime, str]] = [
                (row.captured_at, row.key) for row in selected if row.captured_at is not None
            ]
            dated.sort(reverse=True)
            if len(dated) != len(selected) or (
                count < len(dated) and dated[count - 1][0] == dated[count][0]
            ):
                return _reply(
                    f"촬영 시각을 구분할 수 없어 {len(keys)}장을 그대로 뒀어요. 검토에서 직접 골라 주세요."
                )
            newest = {key for _, key in dated[:count]}
            keep_recent = recent[2].startswith(("남겨", "선택"))
            updated = [key for key in keys if (key in newest) == keep_recent]
        else:
            return self._folder_reason(selected, body.destination)
        return ConversationResponse(
            kind="selection",
            text=f"{len(updated)}장을 골랐어요. 아직 옮기지 않았어요."
            if updated
            else "선택을 모두 해제했어요.",
            selected_keys=updated,
        )

    def _bound_project_care_item(
        self, body: ConversationRequest, care: Any | None
    ) -> CareItem | None:
        """Resolve ONLY the project care item bound to this thread in daemon memory."""
        if body.file_id or care is None:
            return None
        bound_id = self.state.thread_care_item_id(body.thread_id)
        if bound_id is None and body.reading_id is not None:
            reading = self.state.device_readings.get(body.reading_id)
            if reading is not None and reading.thread == body.thread_id and reading.proposal_id:
                bound_id = reading.proposal_id
        if bound_id is None:
            return None
        if body.care_item_id is not None and body.care_item_id != bound_id:
            return None
        result: CareItem | None = care.get_project_item(bound_id)
        return result

    def _project_care_result(self, item: CareItem) -> ConversationResponse:
        """Report live DB + action_batches + steward_cleanup_runs status for one thread-bound project care item."""
        name = item.display_project_name
        size_text = (
            format_bytes_ko(item.total_bytes, iec=True) if item.total_bytes is not None else None
        )
        batch_row: sqlite3.Row | None = None
        if item.batch_id:
            with self.state.db.read_connection() as conn:
                batch_row = conn.execute(
                    """SELECT b.status, b.purged_at, r.status AS run_status,
                              json_array_length(b.plan_json, '$.actions') AS target_count,
                              COUNT(u.entry_id) AS entries, MIN(u.pre_path) AS first_path,
                              SUM(CASE WHEN u.state=b.status AND u.op_kind='quarantine_move'
                                  AND json_extract(b.plan_json, '$.actions[' || u.seq_in_batch || '].source_path')=u.pre_path
                                  AND json_extract(b.plan_json, '$.actions[' || u.seq_in_batch || '].op')=u.op_kind
                                  THEN 1 ELSE 0 END) AS matched
                       FROM action_batches b
                       LEFT JOIN steward_cleanup_runs r ON r.batch_id=b.batch_id
                           AND b.run_id='RUN-S-' || r.id AND r.recipe_id='path_quarantine'
                           AND r.finished_at IS NOT NULL
                       LEFT JOIN undo_ledger u ON u.batch_id=b.batch_id
                       WHERE b.batch_id=? GROUP BY b.batch_id""",
                    (item.batch_id,),
                ).fetchone()

        batch_status = batch_row["status"] if batch_row else None
        run_status = batch_row["run_status"] if batch_row else None
        confirmed = (
            batch_row is not None and run_status == "succeeded" and item.count > 0
            and batch_row["entries"] == item.count == batch_row["target_count"] == batch_row["matched"]
        )
        if confirmed and batch_row is not None and item.count == 1:
            path = Path(batch_row["first_path"])
            name = _sanitize_fact(f"{path.parent.name}/{path.name}")
        if confirmed and batch_status == "ROLLED_BACK":
            return _reply(f"빌드 캐시 {item.count}개({name})를 원래 위치로 되돌렸어요.")
        if batch_status == "UNDOING":
            return _reply(f"{name}의 빌드 캐시 {item.count}개를 원래 위치로 되돌리는 중이에요.")
        if item.status == "running" or batch_status == "COMMITTING":
            return _reply(f"{name}의 빌드 캐시 {item.count}개를 비우는 중이에요.")
        if item.status == "pending" and batch_status is None:
            return ConversationResponse(
                kind="reply",
                proposal_id=item.id,
                text=(
                    f"{name}의 빌드 캐시 {item.count}개는 아직 승인하지 않아 옮기지 않았어요. "
                    "대상과 위치를 확인해 주세요."
                ),
            )
        if item.status == "skipped" and batch_status is None:
            return _reply(
                f"{name}의 빌드 캐시 {item.count}개는 그대로 두기로 하여 옮기지 않았어요."
            )
        if batch_status == "FAILED" or (
            run_status in ("failed", "rejected") and batch_status != "VERIFIED"
        ):
            return _reply(
                f"{name}의 빌드 캐시를 비우지 못했어요. 작업 기록에서 결과를 확인해 주세요."
            )
        if item.status == "review" or batch_status == "NEEDS_REVIEW":
            return _reply(
                f"{name}의 빌드 캐시 처리 결과를 직접 확인해야 해요. 작업 기록에서 상태를 확인해 주세요."
            )
        if (
            item.status == "done"
            and batch_status == "VERIFIED"
            and confirmed
        ):
            if batch_row is not None and batch_row["purged_at"]:
                return _reply(
                    f"{name}의 빌드 캐시를 옮긴 뒤 복원 대기함을 비운 기록이 있어요. "
                    "이 작업만으로 여유 공간이 얼마나 늘었는지는 확인할 수 없어요."
                )
            size_note = f"({size_text})" if size_text else ""
            return _reply(
                f"빌드 캐시 {item.count}개{size_note}를 복원 대기함으로 옮겼어요. "
                f"대상은 ‘{name}’이에요. 대기함은 비우지 않았고 여유 공간 변화는 측정하지 않았어요."
            )
        return _reply(
            f"{name}의 빌드 캐시 처리 결과를 직접 확인해야 해요. 작업 기록에서 상태를 확인해 주세요."
        )

    @staticmethod
    def _photo_result(record: sqlite3.Row) -> ConversationResponse:
        count = record["photo_count"]
        match record["status"]:
            case "VERIFIED":
                return _reply(f"이 대화에서 승인한 사진 {count}장을 옮겼어요.")
            case "ROLLED_BACK":
                # Recovery before an OS move also records ROLLED_BACK.
                return _reply(f"처리 기록상 사진 {count}장은 원래 위치에 있어요.")
            case "COMMITTING":
                return _reply("승인한 사진을 옮기는 중이에요.")
            case "UNDOING":
                return _reply("사진을 원래 위치로 되돌리는 중이에요.")
            case "FAILED":
                return _reply("사진을 옮기지 못했어요. 정리 내역에서 확인해 주세요.")
            case "NEEDS_REVIEW":
                return _reply("사진별 처리 결과를 정리 내역에서 확인해 주세요.")
        return _reply(_NO_RECEIPT)

    @staticmethod
    def _timeline_item_result(item: LedgerTimelineItem) -> ConversationResponse:
        """Render one verified cross-ledger timeline entry in natural Korean 해요체."""
        title = item.title_ko
        if item.status in ("ROLLED_BACK", "restored"):
            return _reply(f"가장 최근에 진행한 '{title}' 작업은 원래 위치로 되돌렸어요.")
        if item.status in ("FAILED", "failed"):
            return _reply(
                f"가장 최근에 시도한 '{title}' 작업을 마치지 못했어요. 정리 내역에서 상태를 확인해 주세요."
            )
        if item.status in ("NEEDS_REVIEW", "review", "blocked"):
            return _reply(
                f"가장 최근 '{title}' 작업은 확인이 필요해요. 정리 내역에서 결과를 확인해 주세요."
            )
        if item.status == "handoff" or item.outcome == "handoff":
            return _reply(
                f"가장 최근 '{title}' 항목은 터미널에서 직접 실행할 수 있게 명령을 안내해 드렸어요."
            )
        size = item.bytes_moved if item.bytes_moved is not None else item.bytes_reclaimed
        size_note = f" ({format_bytes_ko(size, iec=True)})" if size > 0 else ""
        if item.reversibility == "undoable" or item.can_undo:
            return _reply(
                f"가장 최근에 '{title}'{size_note} 작업을 마쳤어요. "
                "정리 내역에서 언제든 원래대로 되돌릴 수 있어요."
            )
        if item.reversibility == "finder_trash" or item.outcome in ("trashed", "swapped"):
            return _reply(
                f"가장 최근에 '{title}'{size_note} 작업을 마치고, 대상 파일은 Finder 휴지통으로 옮겼어요."
            )
        if item.purged_at is not None:
            return _reply(
                f"가장 최근에 '{title}'{size_note} 작업을 마친 뒤 복원 대기함을 비운 기록이 있어요."
            )
        return _reply(f"가장 최근에 '{title}'{size_note} 작업을 마쳤어요.")

    def _result(
        self, body: ConversationRequest, command: str, *, care: Any | None
    ) -> ConversationResponse:
        if body.file_id:
            return _reply(_NO_RECEIPT)
        photo_record = (
            self._selection_record(self.state, body.insight_id, body.batch_id)
            if body.insight_id and body.batch_id
            else None
        )
        has_photo = photo_record is not None and bool(photo_record["photo_count"])
        project_item = self._bound_project_care_item(body, care)
        followup = _RECEIPT_FOLLOWUP_RE.fullmatch(command)
        if not has_photo and (followup or re.search(r"옮겼|옮긴|옮겨졌|이동|복원|되돌렸", command)):
            project_item = self._selected_project(body, care, project_item)
            if not project_item:
                if followup or "방금" in command:
                    return _reply("어떤 작업인지 확인할 수 없어요. 해당 제안을 다시 열어 주세요.")
                return _reply(_NO_RECEIPT)
        has_project = project_item is not None

        mentions_photo = bool(re.search(r"사진|스크린샷", command))
        mentions_cache = bool(
            re.search(r"캐시|빌드|임시보관|보관|비우|비웠|비워|복원대기함|폴더", command)
        )

        if mentions_photo and not mentions_cache:
            return (
                self._photo_result(photo_record)
                if has_photo and photo_record is not None
                else _reply(_NO_RECEIPT)
            )
        if mentions_cache and not mentions_photo:
            if has_project and project_item is not None:
                return self._project_care_result(project_item)
            if (
                body.insight_id is None
                and body.batch_id is None
                and body.care_item_id is None
                and hasattr(self.state, "db")
            ):
                timeline = query_ledger_timeline(
                    self.state.db, limit=10, include_sandbox=False, completed_only=True,
                    ledger=getattr(self.state, "ledger", None),
                )
                cache_item = next(
                    (
                        it
                        for it in timeline.items
                        if it.category in ("cache_build", "dev_tools")
                        or it.source != "action_batches"
                    ),
                    None,
                )
                if cache_item is not None:
                    return self._timeline_item_result(cache_item)
            return _reply(_NO_RECEIPT)
        if has_photo and has_project:
            return _reply(
                "이 대화에 사진 정리와 빌드 캐시 비우기 기록이 모두 있어요. "
                "사진과 빌드 캐시 중 어느 쪽 결과를 확인할까요?"
            )
        if has_photo and photo_record is not None:
            return self._photo_result(photo_record)
        if has_project and project_item is not None:
            return self._project_care_result(project_item)
        if body.insight_id is not None or body.batch_id is not None or body.care_item_id is not None:
            return _reply(_NO_RECEIPT)
        if hasattr(self.state, "db"):
            timeline = query_ledger_timeline(
                self.state.db, limit=10, include_sandbox=False, completed_only=True,
                ledger=getattr(self.state, "ledger", None),
            )
            if timeline.items:
                return self._timeline_item_result(timeline.items[0])
        return _reply(_NO_RECEIPT)

    @staticmethod
    def _project_care_reply(item: CareItem, command: str) -> ConversationResponse | None:
        name = item.display_project_name
        size_part = (
            f" ({format_bytes_ko(item.total_bytes, iec=True)})"
            if item.total_bytes is not None
            else ""
        )
        if _CARE_WHY_SAFE_RE.fullmatch(command):
            return ConversationResponse(
                kind="reply",
                proposal_id=item.id if item.status == "pending" else None,
                text=(
                    f"{name}에서 확인된 빌드 캐시 {item.count}개{size_part}만 비우기 대상이에요. "
                    "소스 코드는 건드리지 않으며, 복원 대기함으로 옮겨 원래 위치로 되돌릴 수 있어요."
                ),
            )
        if _CARE_BUILD_IMPACT_RE.fullmatch(command):
            return ConversationResponse(
                kind="reply",
                proposal_id=item.id if item.status == "pending" else None,
                text=_CACHE_IMPACT,
            )
        return None

    def _matches_project_selection(self, body: ConversationRequest, item_id: str) -> bool:
        bound = self.state.thread_care_item_id(body.thread_id)
        if bound and bound != item_id:
            return False
        if body.reading_id:
            return bool(
                self.state.verify_reading_proposal(
                    thread_id=body.thread_id, reading_id=body.reading_id, item_id=item_id
                )
            )
        return True

    def _project_experience_reply(
        self, body: ConversationRequest, command: str, care: Any | None
    ) -> ConversationResponse | None:
        if body.file_id or body.displayed_keys is not None or body.selected_keys is not None:
            return None
        growth = _CACHE_GROWTH_RE.fullmatch(command)
        if not growth and not _CACHE_REPEAT_RE.fullmatch(command):
            return None
        item_id = body.care_item_id or self.state.thread_care_item_id(body.thread_id)
        general = "캐시" not in command and (growth or command.startswith(("또", "다시", "금방")))
        if not body.care_item_id and body.reading_id:
            reading = self.state.device_readings.get(body.reading_id)
            if reading and reading.thread == body.thread_id:
                if general and not reading.proposal_id:
                    return None
                item_id = item_id or reading.proposal_id
        if general and not item_id and not body.reading_id:
            return None
        item = None
        if item_id and care and self._matches_project_selection(body, item_id):
            with suppress(DahriError, OSError, ValueError, sqlite3.Error):
                item = care.get_item(item_id)
        if item and item.kind != "project" and general:
            return None
        if (
            not item or item.kind != "project" or item.id != item_id
            or item.status != "pending" or item.automatic
        ):
            return ConversationResponse(kind="reply", explained_by="app", text=_CACHE_RESELECT)
        evidence = projects.read_project_experience(self.state, item)
        if growth:
            text = (
                evidence.growth
                if evidence and evidence.growth
                else "지금 기록만으로는 얼마나 늘었는지 확인할 수 없어요."
            )
        elif "지난번" in command:
            text = _last_cleanup_summary(evidence)
        elif not evidence or not evidence.recurring:
            text = "지금 기록만으로는 정리 후 다시 쌓이는 일이 반복됐는지 확인할 수 없어요."
        elif evidence.recurring == evidence.count:
            text = _recurrence_summary(evidence) + " 이번에는 그대로 두는 게 좋아요."
        else:
            text = (
                f"빌드 캐시 {evidence.count}개 중 {evidence.recurring}개만 비운 뒤 빠르게 다시 쌓인 기록이 두 번 이상 있어요. "
                "제안 목록에서 해당 항목을 확인해 주세요."
            )
        return ConversationResponse(kind="reply", explained_by="app", text=text)

    def _selected_project(
        self, body: ConversationRequest, care: Any | None, bound: CareItem | None
    ) -> CareItem | None:
        # Home may ask about a pending offer before detail opens. A receipt always
        # requires the daemon's thread binding, even if the caller supplies an ID.
        item = bound
        if not item and body.care_item_id and care and not body.file_id:
            item = care.get_project_item(body.care_item_id)
            if not item or item.status != "pending" or item.automatic:
                return None
        if not item or (body.batch_id and body.batch_id != item.batch_id):
            return None
        return item if self._matches_project_selection(body, item.id) else None

    def _cache_followup(
        self, body: ConversationRequest, command: str, care: Any | None, bound: CareItem | None
    ) -> ConversationResponse | None:
        if "대기함" in command and "비우" in command and "차이" in command:
            return _reply(_PROJECT_EFFECT)
        folder_why = "폴더" in command and any(word in command for word in ("왜", "이유", "근거"))
        ordinal = _ORDINAL_RE.search(command)
        space = _SPACE_CHANGE_RE.fullmatch(command)
        if not (folder_why or ordinal or space):
            return None
        if ordinal and search_terms(body.message) is not None:
            return None
        card = self._current_insight(body)
        if not space and card and card.payload.personal_topic == "screenshots_pending":
            if folder_why or _NUMBERED_RE.fullmatch(command):
                return self._selection(body, command)
            return _reply("사진 검토에서 옮길 사진을 직접 골라 주세요. 선택은 그대로예요.")

        item = self._selected_project(body, care, bound)
        if not item:
            if body.care_item_id:
                return _reply(_CACHE_RESELECT)
            if space:
                return _reply("지금 여유 공간이 늘었는지 확인할 전후 측정값이 없어요.")
            return _reply("어떤 목록인지 확인할 수 없어요. 해당 항목을 다시 열어 주세요.")
        if item.status != "pending":
            if not space:
                return _reply(_CACHE_RESELECT)
            result = self._project_care_result(item)
            if "여유 공간" not in result.text:
                result.text += " 이 작업의 여유 공간 변화는 확인할 측정값이 없어요."
            return result
        if space:
            return _reply("아직 승인 전이라 옮긴 항목이 없어요. 여유 공간 변화는 측정하지 않았어요.")
        if ordinal:
            number = int(ordinal[2]) if ordinal[2] else _ORDINALS[ordinal[1]]
            if (
                len(item.details) != item.count or not 1 <= number <= item.count
                or _ORDINAL_RE.search(command, ordinal.end())
            ):
                return _reply(_CACHE_RESELECT)
            target = _sanitize_fact(item.details[number - 1])
            advice = "다음 빌드에 쓰려면 체크를 해제해 두세요. " if "빌드" in command else ""
            return _reply(
                f"{number}번은 ‘{target}’이에요. {advice}"
                "선택을 바꾸거나 옮기지 않았어요. ‘옮길 항목 고르기’에서 직접 확인해 주세요."
            )
        return _reply(
            f"점검 당시 최근 7일간 변경이 없고 다시 만들 수 있는 빌드 캐시 {item.count}개를 추렸어요. "
            "이 제안에는 제외한 폴더별 이유가 없어요. 저장 공간 → 프로젝트 빌드 폴더에서 "
            "다시 점검하면 ‘안전을 위해 자동으로 남겨 둔 항목’에 현재 보호 사유가 표시돼요."
        )

    def _interpret(
        self, body: ConversationRequest, *, care: Any | None
    ) -> ConversationResponse | None:
        command = compact_message(body.message)
        match = _CLEANUP_EFFECT_RE.fullmatch(command)
        # Generic “정리 결과” still means the selected action, not a disk measurement.
        if match and (match["all"] or "얼마나" in command or "효과" in command):
            selected = (
                body.care_item_id or body.insight_id or body.batch_id or body.file_id
                or body.selected_keys is not None or body.displayed_keys is not None
            )
            if match["target"] or (selected and not match["all"]):
                text = "이 작업만으로 여유 공간이 얼마나 늘었는지는 확인할 수 없어요."
            else:
                text = _cleanup_effect_text(self.state.ledger.last_quarantine_effect())
            return ConversationResponse(kind="reply", explained_by="app", text=text)
        if _RESULT_RE.fullmatch(command) or _RECEIPT_FOLLOWUP_RE.fullmatch(command):
            return self._result(body, command, care=care)
        if experience := self._project_experience_reply(body, command, care):
            return experience
        bound_care = self._bound_project_care_item(body, care)
        if not body.file_id and _CACHE_QUESTION_RE.fullmatch(command):
            pending = bound_care is not None and bound_care.status == "pending"
            return ConversationResponse(
                kind="reply", text=_CACHE_IMPACT,
                proposal_id=bound_care.id if bound_care and pending else None,
            )
        if followup := self._cache_followup(body, command, care, bound_care):
            return followup
        if bound_care is not None:
            if (not body.care_item_id or _CARE_BUILD_IMPACT_RE.fullmatch(command)) and (
                care_answer := self._project_care_reply(bound_care, command)
            ):
                return care_answer
            active_card = self._current_insight(body)
            is_photo_card = (
                active_card is not None
                and active_card.payload.personal_topic == "screenshots_pending"
            )
            if (
                bound_care.status == "pending"
                and not is_photo_card
                and _CARE_APPROVE_RE.fullmatch(command)
            ):
                return ConversationResponse(
                    kind="reply",
                    proposal_id=bound_care.id,
                    text="파일은 아직 옮기지 않았어요. 대상과 위치를 확인한 뒤 ‘응, 비워 줘’ 버튼을 눌러 실행해 주세요.",
                )
        elif body.care_item_id and care is not None and _CARE_APPROVE_RE.fullmatch(command):
            qa_item: CareItem | None = care.get_item(body.care_item_id)
            if qa_item is not None and qa_item.status == "pending":
                btn = "응, 비워 줘" if qa_item.kind == "project" else qa_item.action
                return ConversationResponse(
                    kind="reply",
                    proposal_id=qa_item.id if qa_item.kind == "project" else None,
                    text=f"파일은 아직 변경하지 않았어요. 위 제안에서 ‘{btn}’ 버튼을 눌러 실행해 주세요.",
                )
        if _DEVICE_RE.fullmatch(command):
            return ConversationResponse(
                kind="reply",
                follow_up="device",
                text="앱을 여러 개 열었을 때 느린가요? 전체 상태나 메모리, 남은 저장 공간을 하나씩 확인할 수 있어요.",
            )
        if _SNOOZE_RE.fullmatch(command):
            card = self._current_insight(body)
            if (
                card is None
                or card.kind != "personal_suggestion"
                or card.status == "snoozed"
                or card.severity == "urgent"
            ):
                return _reply("하루 미룰 저장 공간 알림 한 건을 먼저 열어 주세요.")
            return ConversationResponse(kind="snooze", text="이 저장 공간 알림의 하루 보류를 요청해요.")
        if re.fullmatch(
            r"(?:모델|알림|관찰)?설정(?:창)?(?:열어|보여|으로가|보기)?(?:줘|주세요)?", command
        ):
            return ConversationResponse(kind="settings", text="설정에서 변경할 항목을 확인해 주세요.")
        if _REVIEW_RE.fullmatch(command):
            return ConversationResponse(
                kind="review", text="검토에서 변경 내용을 확인하고 승인해 주세요."
            )
        if (
            _RECENT_RE.fullmatch(command)
            or _SELECT_ALL_RE.fullmatch(command)
            or _CLEAR_RE.fullmatch(command)
        ):
            return self._selection(body, command)
        if not body.care_item_id:
            generic_why = command in ("왜", "왜요", "이유", "이유알려줘", "근거", "근거알려줘")
            if (generic_why or _FILE_QUESTION_RE.fullmatch(command)) and (
                reason := self._search_reason(body)
            ):
                return reason
            asks_about_card = re.fullmatch(
                r"(?:왜.*(?:추천|제안|소식|알림|사진|스크린샷).*|(?:추천|제안)(?:한)?이유.*)",
                command,
            )
            if (generic_why or asks_about_card) and (card := self._current_insight(body)):
                return _reply(card.body_ko)
            if _WHY_RE.fullmatch(command):
                return _clarify()
        if re.search(r"(?:옮겨|옮기|모아|넣어|넣고|삭제해|지워|정리해)", command) and re.search(
            r"(?:초안|최종본|제외|만옮|놔둬|빼고|바꾸지|파일을?정리|지워|삭제해)", command
        ):
            return ConversationResponse(
                kind="reply",
                follow_up="files",
                text="파일을 변경하지 않았어요. 조건에 맞는 파일을 직접 골라 주세요. 실행 전에 이름과 경로를 확인할 수 있어요.",
            )
        if (query := search_terms(body.message)) is not None:
            return self._search(query)
        return None

    async def _chat_model(self) -> object:
        provider = self.state.config.conversation_provider
        if provider == "apple":
            return self.state.apple_chat
        if provider == "local":
            pack = self.state.model_manager.optional_chat(self.state.config)
            if pack.running is not True and not await self._can_prepare():
                raise LocalInferenceUnavailableError(
                    "지금은 모델 준비를 잠시 미룰게요.", details={"subcode": "E_HOST_BUSY"}
                )
            return await self._optional_model()
        if provider == "ollama":
            saved = self.state.config.chat_ollama
            factory = self._probe_factory(self.state)
            if not factory or not saved or not saved.base_url or not saved.chat_model:
                raise ValueError
            return factory(ollama_chat_spec(saved.base_url, saved.chat_model))
        if provider == "profile":
            return self.state.inference
        return None

    async def _explain(self, reading: DeviceReading, command: str) -> ConversationResponse:
        before = self.state.config
        response = ConversationResponse(
            kind="reply",
            follow_up=reading.metric,
            reading=reading,
            explained_by="app",
            text=reading.render(),
        )
        if reading.next_step == "retry":
            return response
        if reading.metric == "memory" and reading.pressure in ("warn", "critical"):
            response.text = reading.render(explanations(reading)[1] + " " + reading.reason)
            return response
        options = explanations(reading)
        # Only a normalized, fixed question goes to the provider. No names, paths,
        # measured numbers, transcript, proposal or action identifiers.
        question = (
            "많이 쓰는데 왜 정상이야?"
            if reading.metric == "memory" and "정상" in command
            else "메모리 여유가 무슨 뜻이야?"
            if reading.metric == "memory"
            else "전체 상태 점수는 어떻게 보나요?"
            if reading.metric == "status"
            else "남은 저장 공간으로 뭘 알 수 있어?"
        )
        response.text = reading.render(options[0] + " " + reading.reason)
        if before.conversation_provider == "off":
            return response
        prompt = (
            f"질문 ‘{question}’에 더 알맞은 설명을 골라 그 문장만 그대로 써 주세요.\n"
            f"{options[0]}\n{options[1]}"
        )
        try:
            if (
                before.conversation_provider != "local" and not await self._can_prepare()
            ) or self.state.config is not before:
                return response
            model = await self._chat_model()
            if isinstance(model, ConversationModel):
                line = await asyncio.wait_for(model.converse(prompt, history=[]), timeout=6)
                if self.state.config is before and line.strip() in options:
                    response.text = reading.render(line.strip() + " " + reading.reason)
                    response.explained_by = "model"
        except Exception:
            # Optional phrasing cannot turn a successful observation into an error.
            pass
        return response

    @staticmethod
    def _has_recent_space_intent(body: ConversationRequest) -> bool:
        for turn in reversed((body.history or [])[-4:]):
            if turn.role == "user" and _SPACE_GOAL_RE.fullmatch(compact_message(turn.text)):
                return True
        return False

    async def _device(
        self, care: Any | None, body: ConversationRequest
    ) -> ConversationResponse | None:
        command = compact_message(body.message)
        if body.file_id:
            return None
        active_care: Any = care if care is not None else _NullCare()
        if re.fullmatch(r"메모리(?:사용량[은이]?|압력[은이]?|여유[는가]?)무슨뜻이야", command):
            return _reply(
                "메모리 사용량은 지금 쓰는 양이고, 여유는 앱에 필요한 메모리를 더 내줄 수 있는 정도예요. "
                "Mac은 남는 메모리도 캐시로 쓰기 때문에 사용량이 많아도 여유가 있을 수 있어요."
            )
        if _MEMORY_RE.fullmatch(command):
            reading = await asyncio.to_thread(read_memory, self.state, body.thread_id)
        elif _SPACE_GOAL_RE.fullmatch(command):
            reading = await asyncio.to_thread(
                read_storage, self.state, active_care, body.thread_id, space_intent=True
            )
        elif _STORAGE_RE.fullmatch(command):
            space_intent = self._has_recent_space_intent(body)
            reading = await asyncio.to_thread(
                read_storage, self.state, active_care, body.thread_id, space_intent=space_intent
            )
        elif _STATUS_RE.fullmatch(command):
            reading = await asyncio.to_thread(read_status, self.state, body.thread_id)
        elif _WHY_RE.fullmatch(command):
            if body.care_item_id:
                return None
            if body.reading_id:
                previous = self.state.device_readings.get(body.reading_id)
                if not previous or previous.thread != body.thread_id:
                    return _clarify()
                return await self._explain(previous, command)
            if not body.insight_id and not body.history:
                return _clarify()
            return None
        else:
            return None
        # Opaque references survive a web/menu handoff but never leave the daemon.
        if len(self.state.device_readings) >= 64:
            self.state.device_readings.pop(next(iter(self.state.device_readings)))
        self.state.device_readings[reading.id] = reading
        if reading.metric == "storage" and reading.proposal_id:
            self.state.remember_thread_care(
                body.thread_id, reading.proposal_id, reading_id=reading.id
            )
        return ConversationResponse(
            kind="reply",
            reading=reading,
            text=reading.render(),
            follow_up=reading.metric,
        )

    @staticmethod
    async def _invoke_converse(
        model: ConversationModel,
        message: str,
        *,
        history: list[dict[str, str]],
        proposal_context: str | None,
    ) -> str:
        if proposal_context is not None:
            try:
                sig = inspect.signature(model.converse)
                accepts_ctx = "proposal_context" in sig.parameters or any(
                    p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
                )
            except (TypeError, ValueError):
                accepts_ctx = True
            if accepts_ctx:
                return await model.converse(
                    message, history=history, proposal_context=proposal_context
                )
        return await model.converse(message, history=history)

    def finalize_model_answer(self, answer: str, *, before: object) -> ConversationResponse:
        return finalize_model_answer(answer, config_changed=(self.state.config is not before))

    async def _run_unpinned_fallback(
        self,
        body: ConversationRequest,
        *,
        history: list[dict[str, str]],
        proposal_context: str | None,
        care_item: CareItem | None,
    ) -> str | ConversationResponse:
        if not await self._can_prepare():
            return _busy_unavailable()
        apple_fallback_allowed = False
        try:
            answer = await self._invoke_converse(
                self.state.apple_chat,
                body.message,
                history=history,
                proposal_context=proposal_context,
            )
            if isinstance(answer, str) and answer.strip():
                return answer
            apple_fallback_allowed = True
        except LocalInferenceUnavailableError as exc:
            subcode = exc.details.get("subcode")
            if subcode == "E_CHAT_LENGTH":
                return _length_unavailable()
            if subcode == "E_HOST_BUSY":
                return _busy_unavailable()
            apple_state = exc.details.get("apple_state")
            apple_fallback_allowed = apple_state in (
                None,
                "unsupported",
                "disabled",
                "language",
                "preparing",
                "error",
            )
        except Exception:
            apple_fallback_allowed = True

        if apple_fallback_allowed and isinstance(self.state.inference, ConversationModel):
            if not await self._can_prepare():
                return _busy_unavailable()
            try:
                answer = await self._invoke_converse(
                    self.state.inference,
                    body.message,
                    history=history,
                    proposal_context=proposal_context,
                )
                if isinstance(answer, str) and answer.strip():
                    return answer
            except LocalInferenceUnavailableError as exc:
                if exc.details.get("subcode") == "E_CHAT_LENGTH":
                    return _length_unavailable()
                if exc.details.get("subcode") == "E_HOST_BUSY":
                    return _busy_unavailable()
            except Exception:
                pass

        if care_item is not None:
            return _reply(deterministic_proposal_fallback(care_item))
        return ConversationResponse(
            kind="unavailable",
            text="로컬 모델에 연결할 수 없어요. 파일 검색과 알림 검토는 계속할 수 있어요.",
        )

    async def _run_pinned_provider(
        self,
        body: ConversationRequest,
        *,
        provider: str,
        history: list[dict[str, str]],
        proposal_context: str | None,
        care_item: CareItem | None,
    ) -> str | ConversationResponse:
        try:
            model = await self._chat_model()
        except LocalInferenceUnavailableError as exc:
            if exc.details.get("subcode") == "E_HOST_BUSY":
                return _busy_unavailable()
            if care_item is not None:
                return _reply(deterministic_proposal_fallback(care_item))
            return ConversationResponse(
                kind="unavailable",
                text="대화 모델을 열 수 없어요. 설정에서 연결을 확인해 주세요.",
            )
        except (DahriError, OSError, ValueError, TimeoutError):
            if care_item is not None:
                return _reply(deterministic_proposal_fallback(care_item))
            return ConversationResponse(
                kind="unavailable",
                text="대화 모델을 열 수 없어요. 설정에서 연결을 확인해 주세요.",
            )
        if isinstance(model, ConversationModel):
            try:
                if provider == "apple" and not await self._can_prepare():
                    raise LocalInferenceUnavailableError(
                        "Mac 사용 중", details={"subcode": "E_HOST_BUSY"}
                    )
                answer = await self._invoke_converse(
                    model,
                    body.message,
                    history=history,
                    proposal_context=proposal_context,
                )
                if isinstance(answer, str) and answer.strip():
                    return answer
            except LocalInferenceUnavailableError as exc:
                if exc.details.get("subcode") == "E_CHAT_LENGTH":
                    return _length_unavailable()
                if exc.details.get("subcode") == "E_HOST_BUSY":
                    return _busy_unavailable()
            except Exception:
                # Never propagate a prompt-bearing provider error to the API or debug stream.
                pass
        if care_item is not None:
            return _reply(deterministic_proposal_fallback(care_item))
        return ConversationResponse(
            kind="unavailable",
            text=(
                "Apple Intelligence로 답변을 받지 못했어요. 설정에서 준비 상태를 확인해 주세요."
                if provider == "apple"
                else "로컬 모델에 연결할 수 없어요. 파일 검색과 알림 검토는 계속할 수 있어요."
            ),
        )

    async def converse(
        self, body: ConversationRequest, *, care: Any | None = None
    ) -> ConversationResponse:
        active_care = care if care is not None else self._care
        try:
            result = await self._device(active_care, body)
            if result is None:
                result = await asyncio.to_thread(self._interpret, body, care=active_care)
        except (DahriError, OSError, ValueError, sqlite3.Error):
            return ConversationResponse(
                kind="unavailable", text="자료를 확인할 수 없어요. 다시 시도해 주세요."
            )
        if result is not None:
            return result

        care_item = None
        if body.care_item_id and active_care is not None:
            try:
                care_item = await asyncio.to_thread(active_care.get_item, body.care_item_id)
            except (DahriError, OSError, ValueError, sqlite3.Error):
                return ConversationResponse(
                    kind="reply", explained_by="app", text="확인할 제안을 다시 열어 주세요."
                )
        before = self.state.config
        question = _PROJECT_QUESTIONS.get(compact_message(body.message))
        experience = None
        if (
            question and body.care_item_id and not body.file_id
            and body.displayed_keys is None and body.selected_keys is None
            and (care_item is None or care_item.kind == "project")
        ):
            if (
                care_item is None or care_item.id != body.care_item_id
                or care_item.status != "pending" or care_item.automatic
                or not self._matches_project_selection(body, care_item.id)
            ):
                return ConversationResponse(kind="reply", explained_by="app", text=_CACHE_RESELECT)
            experience = await asyncio.to_thread(projects.read_project_experience, self.state, care_item)
            if self.state.config is not before:
                return _config_changed()
            if not experience or not (experience.growth or experience.recurring):
                return _project_explanation(
                    "지금 기록만으로는 캐시가 얼마나 늘었는지, 비운 뒤 다시 쌓였는지 확인할 수 없어요."
                )

        evidence = _project_evidence(experience)
        provider = before.conversation_provider
        if provider == "off":
            if evidence:
                return _project_explanation(evidence)
            # The two fixed help choices are also usable without a language model.
            if compact_message(body.message) == "저장공간과메모리는어떻게달라":
                return _reply(
                    "파일은 디스크에 남고, 실행 중인 앱은 메모리(RAM)를 씁니다. 앱을 종료하면 그 앱이 쓰던 메모리를 다시 쓸 수 있어요."
                )
            if care_item is not None:
                return _reply(deterministic_proposal_fallback(care_item))
            return ConversationResponse(
                kind="reply",
                follow_up="device",
                text="자유 대화는 꺼져 있어요. 아래 항목을 고르거나 AI 모델 설정에서 켜 주세요.",
            )

        proposal_context = build_proposal_context(care_item, experience) if care_item else None
        if evidence:
            prompt = (
                f"질문 ‘{question}’에 답할 때 무엇부터 설명할까요? "
                f"아래 두 문장 중 하나만 그대로 써 주세요.\n{_EVIDENCE_FIRST}\n{_EFFECT_FIRST}"
            )
            body = ConversationRequest(message=prompt)
        history = [turn.model_dump() for turn in (body.history or [])[-8:]]

        if before.chat_provider is None and before.selection_source != "environment":
            answer = await self._run_unpinned_fallback(
                body, history=history, proposal_context=proposal_context, care_item=care_item
            )
        else:
            answer = await self._run_pinned_provider(
                body, provider=provider, history=history,
                proposal_context=proposal_context, care_item=care_item,
            )
        if evidence:
            if self.state.config is not before:
                return _config_changed()
            if isinstance(answer, str):
                return _project_explanation(evidence, answer)
            if answer.kind == "reply":
                return _project_explanation(evidence)
        if isinstance(answer, str):
            return self.finalize_model_answer(answer, before=before)
        return answer


__all__ = [
    "COMPLETION_CLAIM_RE",
    "ChatStatus",
    "ConversationEngine",
    "ConversationHit",
    "ConversationModel",
    "ConversationRequest",
    "ConversationResponse",
    "ConversationTurn",
    "ProviderChoice",
    "build_proposal_context",
    "compact_message",
    "deterministic_proposal_fallback",
    "finalize_model_answer",
]
