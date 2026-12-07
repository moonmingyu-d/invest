"""수집한 메시지를 Claude로 요약한다.

원칙: '없는 말을 만들지 않는 것'이 최우선이다. 투자 정보 요약에서 환각은
그냥 틀린 게 아니라 돈이 나가는 오류라서, 프롬프트에서 추론/보완을 금지하고
모든 항목에 원문 메시지 번호(#1234)를 달게 한다.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import anthropic

from .config import Config
from .prompts import MERGE_PROMPT, SYSTEM_PROMPT
from .telegram import Msg, transcript

# 한 번에 넘길 최대 입력 토큰. 모델 컨텍스트(1M)보다 훨씬 낮게 잡는다 —
# 입력이 길수록 요약 품질이 떨어지고, 넘치면 map-reduce로 나누는 편이 낫다.
MAX_CHUNK_TOKENS = 120_000
MAX_OUTPUT_TOKENS = 32_000

# 실행 후 대략적인 비용을 보여주기 위한 단가(USD / 100만 토큰).
PRICING = {
    "claude-opus-5": (5.0, 25.0),
    "claude-opus-4-8": (5.0, 25.0),
    "claude-sonnet-5": (2.0, 10.0),
    "claude-haiku-4-5": (1.0, 5.0),
}


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    calls: int = 0
    fallback_models: list[str] = field(default_factory=list)

    def add(self, message) -> None:
        self.input_tokens += message.usage.input_tokens
        self.output_tokens += message.usage.output_tokens
        self.calls += 1
        if message.model and message.model not in self.fallback_models:
            self.fallback_models.append(message.model)

    def cost_usd(self, model: str) -> float | None:
        rates = PRICING.get(model)
        if not rates:
            return None
        in_rate, out_rate = rates
        return (self.input_tokens * in_rate + self.output_tokens * out_rate) / 1_000_000

    def describe(self, model: str) -> str:
        cost = self.cost_usd(model)
        line = (
            f"API 호출 {self.calls}회 | 입력 {self.input_tokens:,} 토큰 "
            f"| 출력 {self.output_tokens:,} 토큰"
        )
        if cost is not None:
            line += f" | 약 ${cost:.3f}"
        return line


class SummarizeError(RuntimeError):
    pass


def build_client(cfg: Config) -> anthropic.Anthropic:
    if cfg.anthropic_api_key:
        return anthropic.Anthropic(api_key=cfg.anthropic_api_key)
    return anthropic.Anthropic()  # 환경변수 / `ant auth login` 프로필 사용


def _call(client: anthropic.Anthropic, cfg: Config, system: str, user: str, usage: Usage) -> str:
    # 입력이 길고 출력도 길 수 있으므로 스트리밍으로 보낸다(HTTP 타임아웃 회피).
    # fallbacks: 안전 분류기가 요청을 거절하는 드문 경우에 서버가 대체 모델로 넘긴다.
    extra = {}
    if cfg.effort:
        # effort 는 같은 모델 안에서 사고 깊이/토큰 지출을 조절하는 레버다.
        # 모델을 낮추기 전에 먼저 시도해 볼 값(기본값은 high).
        extra["output_config"] = {"effort": cfg.effort}

    with client.beta.messages.stream(
        model=cfg.model,
        max_tokens=MAX_OUTPUT_TOKENS,
        system=system,
        messages=[{"role": "user", "content": user}],
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        **extra,
    ) as stream:
        message = stream.get_final_message()

    if message.stop_reason == "refusal":
        detail = getattr(message.stop_details, "explanation", None) or ""
        raise SummarizeError(f"모델이 요청을 거절했습니다. {detail}".strip())

    usage.add(message)
    parts = [block.text for block in message.content if block.type == "text"]
    text = "\n".join(p for p in parts if p).strip()
    if not text:
        raise SummarizeError("모델이 빈 응답을 반환했습니다.")
    return text


def _count_tokens(client: anthropic.Anthropic, cfg: Config, system: str, user: str) -> int:
    result = client.messages.count_tokens(
        model=cfg.model,
        system=system,
        messages=[{"role": "user", "content": user}],
    )
    return result.input_tokens


def _chunk_by_chars(messages: list[Msg], max_chars: int) -> list[list[Msg]]:
    chunks: list[list[Msg]] = []
    current: list[Msg] = []
    size = 0
    for msg in messages:
        line_len = len(msg.as_line()) + 1
        if current and size + line_len > max_chars:
            chunks.append(current)
            current, size = [], 0
        current.append(msg)
        size += line_len
    if current:
        chunks.append(current)
    return chunks


def summarize(
    cfg: Config,
    chat_title: str,
    messages: list[Msg],
    client: anthropic.Anthropic | None = None,
) -> tuple[str, Usage]:
    """메시지 묶음을 마크다운 요약으로 바꾼다. 길면 나눠 요약 후 합친다."""
    if not messages:
        raise SummarizeError("요약할 메시지가 없습니다.")

    client = client or build_client(cfg)
    usage = Usage()

    header = (
        f"방 이름: {chat_title}\n"
        f"기간: {messages[0].date:%Y-%m-%d %H:%M} ~ {messages[-1].date:%Y-%m-%d %H:%M} (UTC)\n"
        f"메시지 수: {len(messages)}개\n\n"
        "--- 대화 원문 ---\n"
    )
    body = transcript(messages)
    total_tokens = _count_tokens(client, cfg, SYSTEM_PROMPT, header + body)

    if total_tokens <= MAX_CHUNK_TOKENS:
        return _call(client, cfg, SYSTEM_PROMPT, header + body, usage), usage

    # 실측 토큰으로 '글자당 토큰' 비율을 잡아 안전하게 나눈다.
    chars_per_token = len(body) / max(total_tokens, 1)
    max_chars = int(MAX_CHUNK_TOKENS * chars_per_token * 0.9)
    chunks = _chunk_by_chars(messages, max_chars)

    partials: list[str] = []
    for index, chunk in enumerate(chunks, start=1):
        chunk_header = (
            f"방 이름: {chat_title} (부분 {index}/{len(chunks)})\n"
            f"기간: {chunk[0].date:%Y-%m-%d %H:%M} ~ {chunk[-1].date:%Y-%m-%d %H:%M} (UTC)\n"
            f"메시지 수: {len(chunk)}개\n\n"
            "--- 대화 원문 ---\n"
        )
        partials.append(_call(client, cfg, SYSTEM_PROMPT, chunk_header + transcript(chunk), usage))

    merged_input = "\n\n".join(
        f"=== 부분 요약 {i} ===\n{p}" for i, p in enumerate(partials, start=1)
    )
    final = _call(client, cfg, SYSTEM_PROMPT + "\n\n" + MERGE_PROMPT, merged_input, usage)
    return final, usage
