"""Telethon(본인 계정 MTProto)으로 방 목록/메시지를 읽고, 요약을 다시 보낸다.

봇 API를 쓰지 않는 이유: 봇은 자신이 초대되기 전의 과거 메시지를 읽을 수 없고,
그룹에서 privacy mode 때문에 일반 대화도 받지 못한다. '밀린 200개 따라잡기'는
본인 계정으로만 가능하다.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable

from telethon import TelegramClient
from telethon.tl.types import Channel, Chat, User

from .config import KST_OFFSET_HOURS, Config

KST = timezone(timedelta(hours=KST_OFFSET_HOURS))

# 텔레그램 단일 메시지 길이 상한(4096자)보다 여유를 두고 자른다.
TELEGRAM_CHUNK_LIMIT = 3800


@dataclass
class Msg:
    id: int
    date: datetime
    sender: str
    text: str
    link: str
    reply_to: int | None = None
    forwarded_from: str | None = None
    media: str | None = None  # 내려받은 첨부 파일 경로(상대 경로, / 구분)

    def as_line(self) -> str:
        """LLM에 넘길 한 줄 표현. 메시지 번호를 붙여 출처 추적이 가능하게 한다."""
        head = f"[#{self.id} | {self.date.astimezone(KST):%m-%d %H:%M} | {self.sender}"
        if self.forwarded_from:
            head += f" | 전달:{self.forwarded_from}"
        if self.reply_to:
            head += f" | →#{self.reply_to}"
        line = f"{head}] {self.text}"
        if self.media:
            line += f" (첨부: {self.media})"
        return line


def build_client(cfg: Config) -> TelegramClient:
    return TelegramClient(cfg.session, cfg.api_id, cfg.api_hash)


def _display_name(entity) -> str:
    if entity is None:
        return "알수없음"
    if isinstance(entity, User):
        name = " ".join(p for p in (entity.first_name, entity.last_name) if p)
        return name or (entity.username and f"@{entity.username}") or f"user{entity.id}"
    title = getattr(entity, "title", None)
    return title or f"id{getattr(entity, 'id', '?')}"


def _media_label(message) -> str:
    for attr, label in (
        ("photo", "[사진]"),
        ("video", "[영상]"),
        ("voice", "[음성]"),
        ("audio", "[오디오]"),
        ("sticker", "[스티커]"),
        ("poll", "[투표]"),
        ("contact", "[연락처]"),
        ("geo", "[위치]"),
        ("document", "[파일]"),
    ):
        if getattr(message, attr, None):
            return label
    return ""


def _downloadable(message, max_bytes: int) -> bool:
    """보관·요약 가치가 큰 첨부만 받는다: 사진, 이미지 파일, PDF.

    영상·음성·스티커는 용량에 비해 투자 정보가 적어 표시만 남긴다.
    """
    file = getattr(message, "file", None)
    if file is None:
        return False
    if getattr(message, "photo", None):
        kind_ok = True
    else:
        mime = (getattr(file, "mime_type", None) or "").lower()
        kind_ok = bool(getattr(message, "document", None)) and (
            mime.startswith("image/") and mime != "image/webp"  # webp 문서는 대개 스티커
            or mime == "application/pdf"
        )
    size = getattr(file, "size", None) or 0
    return kind_ok and size <= max_bytes


async def _download(message, media_dir: Path) -> str | None:
    """이미 받은 파일이 있으면 재사용하고, 없으면 '<메시지번호>.<확장자>' 로 받는다."""
    media_dir.mkdir(parents=True, exist_ok=True)
    existing = sorted(media_dir.glob(f"{message.id}.*"))
    if existing:
        return existing[0].as_posix()
    # 확장자 없이 넘기면 Telethon이 파일 종류에 맞는 확장자를 붙인다.
    saved = await message.download_media(file=str(media_dir / str(message.id)))
    if not saved:
        return None
    path = Path(saved)
    try:
        path = path.relative_to(Path.cwd())
    except ValueError:
        pass
    return path.as_posix()


def _link_base(entity) -> str | None:
    username = getattr(entity, "username", None)
    if username:
        return f"https://t.me/{username}"
    entity_id = getattr(entity, "id", None)
    if entity_id and isinstance(entity, Channel):
        # 비공개 채널/슈퍼그룹은 t.me/c/<내부id>/<메시지id> 형태로 열린다.
        return f"https://t.me/c/{entity_id}"
    return None


def _forward_name(message) -> str | None:
    fwd = getattr(message, "forward", None)
    if not fwd:
        return None
    if getattr(fwd, "from_name", None):
        return fwd.from_name
    chat = getattr(fwd, "chat", None) or getattr(fwd, "sender", None)
    return _display_name(chat) if chat else "전달됨"


async def resolve_entity(client: TelegramClient, spec: str):
    """'-1001234567890' / '@channel' / 't.me/...' / 방 제목 중 아무거나 받는다."""
    spec = spec.strip()
    try:
        if spec.lstrip("-").isdigit():
            return await client.get_entity(int(spec))
        if spec.startswith("@") or "t.me/" in spec:
            return await client.get_entity(spec)
    except (ValueError, TypeError):
        pass

    # 제목으로 준 경우: 내 대화 목록에서 찾는다.
    lowered = spec.lower()
    async for dialog in client.iter_dialogs():
        title = (dialog.name or "").lower()
        if title == lowered:
            return dialog.entity
    async for dialog in client.iter_dialogs():
        if lowered in (dialog.name or "").lower():
            return dialog.entity
    raise LookupError(f"'{spec}' 에 해당하는 방을 찾지 못했습니다. `chats` 명령으로 확인하세요.")


def matches_keywords(title: str, keywords: list[str]) -> bool:
    """제목에 키워드 중 하나라도 들어 있으면 True (대소문자·공백 차이 무시)."""
    norm = "".join(title.split()).lower()
    return any("".join(k.split()).lower() in norm for k in keywords if k.strip())


async def list_groups(client: TelegramClient) -> list[dict]:
    """요약 대상이 될 만한 그룹/채널만 추린다(1:1 DM 제외)."""
    rows: list[dict] = []
    async for dialog in client.iter_dialogs():
        entity = dialog.entity
        if not isinstance(entity, (Chat, Channel)):
            continue
        kind = "채널" if isinstance(entity, Channel) and entity.broadcast else "그룹"
        rows.append(
            {
                "id": dialog.id,
                "title": dialog.name or "(제목없음)",
                "kind": kind,
                "username": getattr(entity, "username", None),
                "unread": dialog.unread_count,
                "entity": entity,
            }
        )
    return rows


async def fetch_messages(
    client: TelegramClient,
    entity,
    *,
    min_id: int = 0,
    max_id: int = 0,
    since: datetime | None = None,
    limit: int | None = None,
    media_dir: Path | None = None,
    media_max_mb: float = 20,
) -> list[Msg]:
    """min_id 이후(또는 since 이후)의 메시지를 시간순으로 돌려준다.

    min_id 는 체크포인트(직전 실행에서 마지막으로 읽은 메시지)로 쓰고,
    since 는 체크포인트가 없는 첫 실행에서 '최근 N일' 범위를 잡는 데 쓴다.
    max_id 를 주면 그 번호 '미만'까지만 가져온다(0 = 제한 없음).
    media_dir 를 주면 사진·이미지·PDF 첨부를 그 폴더에 내려받는다.
    """
    max_bytes = int(media_max_mb * 1024 * 1024)
    link_base = _link_base(entity)
    collected: list[Msg] = []

    # 최신 메시지부터 거슬러 올라가면서 조건을 벗어나면 멈춘다.
    async for message in client.iter_messages(entity, limit=limit, min_id=min_id, max_id=max_id):
        if since is not None and message.date < since:
            break
        if getattr(message, "action", None):
            continue  # 입장/퇴장 같은 시스템 메시지는 버린다.

        text = (message.text or "").strip()
        label = _media_label(message)
        if label:
            text = f"{label} {text}".strip()
        if not text:
            continue

        media = None
        if media_dir is not None and _downloadable(message, max_bytes):
            try:
                media = await _download(message, media_dir)
            except Exception as exc:  # noqa: BLE001 - 첨부 하나 실패로 수집 전체를 멈추지 않는다
                text += f" (첨부 다운로드 실패: {type(exc).__name__})"

        sender = getattr(message, "post_author", None) or _display_name(
            getattr(message, "sender", None)
        )
        collected.append(
            Msg(
                id=message.id,
                date=message.date,
                sender=sender,
                text=text,
                link=f"{link_base}/{message.id}" if link_base else "",
                reply_to=getattr(message, "reply_to_msg_id", None),
                forwarded_from=_forward_name(message),
                media=media,
            )
        )

    collected.reverse()  # 시간 오름차순
    return collected


def split_for_telegram(text: str, limit: int = TELEGRAM_CHUNK_LIMIT) -> list[str]:
    """4096자 제한에 맞춰 줄 단위로 안전하게 쪼갠다."""
    chunks: list[str] = []
    current = ""
    for line in text.split("\n"):
        while len(line) > limit:  # 한 줄 자체가 너무 길면 강제로 자른다.
            if current:
                chunks.append(current.rstrip())
                current = ""
            chunks.append(line[:limit])
            line = line[limit:]
        if len(current) + len(line) + 1 > limit:
            chunks.append(current.rstrip())
            current = ""
        current += line + "\n"
    if current.strip():
        chunks.append(current.rstrip())
    return chunks or [text]


async def send_digest(client: TelegramClient, target: str, text: str) -> None:
    """요약을 텔레그램으로 보낸다. 마크다운 파싱은 끄고 원문 그대로 보낸다.

    (요약문에 *, _, [ 같은 문자가 섞이면 파싱 에러로 전송이 통째로 실패한다.)
    """
    destination = "me" if target == "me" else target
    for chunk in split_for_telegram(text):
        await client.send_message(destination, chunk, parse_mode=None, link_preview=False)


def parse_since(raw: str | None) -> datetime | None:
    """'3d', '12h', '90m', '2026-09-01' 을 UTC datetime 으로."""
    if not raw:
        return None
    raw = raw.strip().lower()
    units = {"d": "days", "h": "hours", "m": "minutes"}
    if raw[-1] in units and raw[:-1].replace(".", "", 1).isdigit():
        delta = timedelta(**{units[raw[-1]]: float(raw[:-1])})
        return datetime.now(timezone.utc) - delta
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError as exc:
        raise ValueError(f"--since 형식이 잘못됐습니다: {raw!r} (예: 3d, 12h, 2026-09-01)") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=KST)
    return parsed.astimezone(timezone.utc)


def transcript(messages: Iterable[Msg]) -> str:
    return "\n".join(m.as_line() for m in messages)
