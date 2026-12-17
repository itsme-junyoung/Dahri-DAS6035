"""ACE Prefix-Cached Context Assembler (num_ctx=8192 and proportional 4096)."""

from __future__ import annotations

import hashlib

from dahri_core.config import BUDGET_4096, BUDGET_8192
from dahri_core.errors import ValidationDahriError
from dahri_core.schemas import AssembledContext, ContextBudgetLimits, ModelProfileSpec
from dahri_core.workers.prompt import estimate_tokens, input_budget, system_prompt


def _fit_records(text: str, budget: int, *, newest: bool = False) -> str:
    """Keep only whole, newline-delimited records. History retains its newest suffix."""
    if budget <= 0:
        return ""
    if estimate_tokens(text) <= budget:
        return text
    records = text.splitlines(keepends=True)
    kept = []
    for record in reversed(records) if newest else records:
        budget -= estimate_tokens(record)
        if budget < 0:
            break
        kept.append(record)
    return "".join(reversed(kept) if newest else kept)


def budget_for_profile(profile: ModelProfileSpec) -> ContextBudgetLimits:
    """Return exact context budget limits scaled for num_ctx=8192 or 4096."""
    if profile.context_budget is not None:
        return profile.context_budget
    return BUDGET_4096 if profile.num_ctx == 4096 else BUDGET_8192


def assemble_context(
    *,
    instr: str,
    tools: str,
    retrieve: str,
    memory: str,
    history: str,
    state: str,
    profile: ModelProfileSpec,
) -> AssembledContext:
    """Assemble C = A(f_instr, f_tools | f_retrieve, f_memory, f_history, f_state; budget).

    Never truncates f_instr, f_tools, or f_state. On dynamic overflow, trims in strict
    priority order: f_history -> f_retrieve -> f_memory.
    """
    limits = budget_for_profile(profile)

    instructions = system_prompt(instr)
    static_prefix = f"{instructions}\n\n[TOOLS]\n{tools}"
    prefix_hash = hashlib.sha256(static_prefix.encode("utf-8")).hexdigest()
    required = f"[STATE]\n{state}"
    dynamic_cap = (
        limits.tokens_retrieve + limits.tokens_memory + limits.tokens_history + limits.tokens_state
    )
    available = input_budget(profile.num_ctx, limits.output_reserve) - estimate_tokens(
        static_prefix
    )
    remaining = min(dynamic_cap, available) - estimate_tokens(required)
    if remaining < 0:
        raise ValidationDahriError(
            "파일 목록과 요청 조건을 한 번에 처리하기 어려워요. 파일 수를 줄여 주세요.",
            param="context",
        )

    # Allocate high-priority optional sections first, counting their labels and separators.
    def section(label: str, text: str, limit: int, *, newest: bool = False) -> str:
        nonlocal remaining
        overhead = estimate_tokens(f"[{label}]\n\n\n")
        kept = _fit_records(text, min(limit, remaining - overhead), newest=newest)
        if kept:
            remaining -= overhead + estimate_tokens(kept)
        return kept

    mem_text = section("MEMORY", memory, limits.tokens_memory)
    ret_text = section("RETRIEVE", retrieve, limits.tokens_retrieve)
    hist_text = section("HISTORY", history, limits.tokens_history, newest=True)
    sections = (("RETRIEVE", ret_text), ("MEMORY", mem_text), ("HISTORY", hist_text))
    dynamic_suffix = (
        "".join(f"[{label}]\n{text}\n\n" for label, text in sections if text) + required
    )

    return AssembledContext(
        static_prefix=static_prefix,
        dynamic_suffix=dynamic_suffix,
        tokens_instr=estimate_tokens(instructions),
        tokens_tools=estimate_tokens(tools),
        tokens_retrieve=estimate_tokens(ret_text),
        tokens_memory=estimate_tokens(mem_text),
        tokens_history=estimate_tokens(hist_text),
        tokens_state=estimate_tokens(state),
        prefix_hash=prefix_hash,
    )


def compute_prefix_cache_hit_pct(
    *,
    cached_tokens: int | None = None,
    prompt_eval_count: int | None = None,
    total_prompt_tokens: int = 0,
    prefix_hash_matched: bool = False,
) -> float:
    """Compute clamped [0.0, 100.0] KV prefix cache hit percentage for oMLX or Ollama."""
    if total_prompt_tokens <= 0:
        return 0.0
    if cached_tokens is not None and cached_tokens > 0:
        pct = (cached_tokens / total_prompt_tokens) * 100.0
        return round(min(100.0, max(0.0, pct)), 2)
    if prefix_hash_matched and prompt_eval_count is not None and prompt_eval_count >= 0:
        reused = max(0, total_prompt_tokens - prompt_eval_count)
        pct = (reused / total_prompt_tokens) * 100.0
        return round(min(100.0, max(0.0, pct)), 2)
    return 0.0


__all__ = [
    "assemble_context",
    "budget_for_profile",
    "compute_prefix_cache_hit_pct",
    "estimate_tokens",
]
