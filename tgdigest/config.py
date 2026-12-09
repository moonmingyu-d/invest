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
    chat_keywords: list[str] = field(default_factory=list)
    output: str = "stdout"
    target: str = "me"
    out_dir: str = "data/digests"
    state_path: str = "data/state.json"
    pending_dir: str = "data/pending"
    archive_dir: str = "data/archive"
    media_dir: str = "data/media"
    download_media: bool = True
    summarize_media: bool = True
    media_max_mb: float = 20



def _flag(name: str, default: bool) -> bool:
    raw = os.getenv(name, "").strip().lower()
    if not raw:
        return default
    return raw not in {"0", "false", "off", "no", "n"}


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
        chat_keywords=_split(os.getenv("DIGEST_CHAT_KEYWORDS")),
        output=output,
        target=os.getenv("DIGEST_TARGET", "me").strip() or "me",
        out_dir=os.getenv("DIGEST_OUT_DIR", "data/digests").strip(),
        state_path=os.getenv("DIGEST_STATE", "data/state.json").strip(),
        pending_dir=os.getenv("DIGEST_PENDING_DIR", "data/pending").strip(),
        archive_dir=os.getenv("DIGEST_ARCHIVE_DIR", "data/archive").strip(),
        media_dir=os.getenv("DIGEST_MEDIA_DIR", "data/media").strip(),
        download_media=_flag("DIGEST_DOWNLOAD_MEDIA", True),
        summarize_media=_flag("DIGEST_SUMMARIZE_MEDIA", True),
        media_max_mb=float(os.getenv("DIGEST_MEDIA_MAX_MB", "20") or 20),
    )
