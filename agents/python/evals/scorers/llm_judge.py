"""LLM-as-judge scorer for relevance/completeness — replaces the old
keyword-alias table (``AgentEvaluator._score_completeness``), which counted
a bare ``"$"`` character as satisfying an expected ``price`` field
regardless of whether an actual price appeared.

Not for groundedness — ``db_groundedness.py``'s deterministic DB check is
strictly better whenever there's real data to check a claim against. This
is for the part that isn't mechanically checkable: does the response
actually answer the question and cover what was expected, in a way a
keyword table can't capture (a response can convey a price without the
literal word "price").

Verdicts are cached on ``(case_id, sha256(response_text))`` so re-running a
suite after an unrelated code change doesn't re-spend judge tokens on
unchanged responses.
"""

from __future__ import annotations

import hashlib
import json
import logging

from pydantic import BaseModel, Field, ValidationError

logger = logging.getLogger(__name__)

_JUDGE_INSTRUCTIONS = (
    "你负责评估 AI 购物助手回答的相关性和完整性。"
    "根据用户问题、预期涵盖的字段和实际回答，评价内容实质，而非措辞。"
    "例如，回答表达了价格，即使没有出现‘价格’这个词，也应算作涵盖该信息。"
    "只返回 JSON 对象，不要输出其他文字，格式为："
    '{"score": <0.0到1.0的浮点数>, "reasoning": "<一句话说明>", "failure_mode": <字符串或null>}。'
    "score 为 1.0 表示完全相关且完整，0.5 表示仅回答部分问题或遗漏预期内容，"
    "0.0 表示无关或为空。score 小于 1.0 时，failure_mode 使用简短标签，"
    "例如 missing_field、off_topic 或 empty_response；否则为 null。"
)


class JudgeVerdict(BaseModel):
    score: float = Field(ge=0.0, le=1.0)
    reasoning: str
    failure_mode: str | None = None


# Process-lifetime cache — evals run as a single short-lived CLI invocation,
# so this doesn't need persistence across runs (see baselines for that).
_cache: dict[str, JudgeVerdict] = {}


def _cache_key(case_id: str, response_text: str) -> str:
    digest = hashlib.sha256(response_text.encode("utf-8")).hexdigest()[:16]
    return f"{case_id}:{digest}"


async def judge_response(
    case_id: str,
    user_input: str,
    response_text: str,
    expected_fields: list[str],
) -> JudgeVerdict:
    key = _cache_key(case_id, response_text)
    cached = _cache.get(key)
    if cached is not None:
        return cached

    verdict = await _call_judge(user_input, response_text, expected_fields)
    _cache[key] = verdict
    return verdict


async def _call_judge(user_input: str, response_text: str, expected_fields: list[str]) -> JudgeVerdict:
    from agent_framework import Agent

    from shared.factory import get_chat_client

    judge = Agent(
        client=get_chat_client(),
        instructions=_JUDGE_INSTRUCTIONS,
        name="eval-judge",
    )
    prompt = (
        f"用户问题：{user_input}\n"
        f"预期涵盖：{', '.join(sorted(expected_fields)) or '（无特定要求）'}\n"
        f"助手回答：\n{response_text or '（为空）'}"
    )
    try:
        response = await judge.run(prompt)
    except Exception as exc:
        logger.warning("llm_judge.call_failed error=%s", exc)
        return JudgeVerdict(score=0.0, reasoning=f"judge call failed: {exc}", failure_mode="judge_error")

    return _parse_verdict(response.text or "")


def _parse_verdict(text: str) -> JudgeVerdict:
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = stripped.strip("`")
        if stripped.startswith("json"):
            stripped = stripped[4:]
        stripped = stripped.strip()
    try:
        data = json.loads(stripped)
        return JudgeVerdict(**data)
    except (json.JSONDecodeError, ValidationError, TypeError) as exc:
        logger.warning("llm_judge.unparsable_response error=%s text=%s", exc, text[:200])
        return JudgeVerdict(score=0.0, reasoning="judge response unparsable", failure_mode="judge_error")
