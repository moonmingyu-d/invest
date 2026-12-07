"""환경변수(.env) 로딩과 설정값 검증."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

# 요약 결과를 한국 시간 기준으로 표시한다.
KST_OFFSET_HOURS = 9


class ConfigError(RuntimeError):
    """설정이 비었거나 잘못되었을 때."""


@dataclass
class Config:
    api_id: int
    api_hash: str
    session: str
    chats: list[str] = field(default_factory=list)
    output: str = "stdout"
    target: str = "me"
    out_dir: str = "data/digests"
    anthropic_api_key: str | None = None
    model: str = "claude-opus-5"
    effort: str | None = None  # low|medium|high|xhigh|max (None = API 기본값 high)
    state_path: str = "data/state.json"
    pending_dir: str = "data/pending"

    def require_anthropic(self) -> None:
        # SDK는 ANTHROPIC_API_KEY 외에 `ant auth login` 프로필도 인식하므로
        # 키가 없다고 무조건 막지는 않고, 아무 자격증명도 없을 때만 막는다.
        if not self.anthropic_api_key and not os.getenv("ANTHROPIC_AUTH_TOKEN"):
            profile_dir = Path.home() / ".config" / "anthropic"
            if not profile_dir.exists():
                raise ConfigError(
                    "Claude 자격증명이 없습니다. .env 에 ANTHROPIC_API_KEY 를 넣거나 "
                    "`ant auth login` 으로 로그인하세요."
                )


def _split(raw: str | None) -> list[str]:
    if not raw:
        return []
    return [part.strip() for part in raw.split(",") if part.strip()]


def load_config(env_file: str | None = None) -> Config:
    load_dotenv(env_file or ".env")

    api_id = os.getenv("TELEGRAM_API_ID", "").strip()
    api_hash = os.getenv("TELEGRAM_API_HASH", "").strip()
    if not api_id or not api_hash:
        raise ConfigError(
            "TELEGRAM_API_ID / TELEGRAM_API_HASH 가 없습니다. "
            "https://my.telegram.org 에서 발급 후 .env 에 넣어주세요. "
            "(.env.example 참고)"
        )
    if not api_id.isdigit():
        raise ConfigError(f"TELEGRAM_API_ID 는 숫자여야 합니다: {api_id!r}")

    output = os.getenv("DIGEST_OUTPUT", "stdout").strip().lower()
    if output not in {"telegram", "stdout", "file"}:
        raise ConfigError(f"DIGEST_OUTPUT 은 telegram/stdout/file 중 하나여야 합니다: {output!r}")

    session = os.getenv("TELEGRAM_SESSION", "data/anon").strip()
    Path(session).parent.mkdir(parents=True, exist_ok=True)

    return Config(
        api_id=int(api_id),
        api_hash=api_hash,
        session=session,
        chats=_split(os.getenv("DIGEST_CHATS")),
        output=output,
        target=os.getenv("DIGEST_TARGET", "me").strip() or "me",
        out_dir=os.getenv("DIGEST_OUT_DIR", "data/digests").strip(),
        anthropic_api_key=os.getenv("ANTHROPIC_API_KEY") or None,
        model=os.getenv("DIGEST_MODEL", "claude-opus-5").strip() or "claude-opus-5",
        effort=(os.getenv("DIGEST_EFFORT", "").strip().lower() or None),
        state_path=os.getenv("DIGEST_STATE", "data/state.json").strip(),
        pending_dir=os.getenv("DIGEST_PENDING_DIR", "data/pending").strip(),
    )
