"""커맨드라인 진입점: login / chats / collect / send."""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import datetime, timezone
from pathlib import Path

from telethon import utils as tl_utils

from .config import Config, ConfigError, load_config
from .state import State
from . import pending
from .telegram import (
    KST,
    build_client,
    fetch_messages,
    list_groups,
    parse_since,
    resolve_entity,
    send_digest,
)

DEFAULT_SINCE = "3d"


def _eprint(*args) -> None:
    print(*args, file=sys.stderr)


async def cmd_login(cfg: Config, args) -> int:
    """최초 1회 텔레그램 로그인. 전화번호 → 인증코드 → (2FA 비밀번호)."""
    client = build_client(cfg)
    await client.start()  # 필요한 값을 대화형으로 물어본다
    me = await client.get_me()
    _eprint(f"로그인 완료: {me.first_name or ''} (@{me.username or '유저네임없음'})")
    _eprint(f"세션 파일: {cfg.session}.session — 이 파일은 로그인 상태 그 자체이므로 공유 금지입니다.")
    await client.disconnect()
    return 0


async def _connected(cfg: Config):
    client = build_client(cfg)
    await client.connect()
    if not await client.is_user_authorized():
        await client.disconnect()
        raise ConfigError("텔레그램에 로그인되어 있지 않습니다. 먼저 `python -m tgdigest login` 을 실행하세요.")
    return client


async def cmd_chats(cfg: Config, args) -> int:
    client = await _connected(cfg)
    try:
        rows = await list_groups(client)
    finally:
        await client.disconnect()

    if not rows:
        _eprint("참여 중인 그룹/채널이 없습니다.")
        return 1

    keyword = (args.search or "").lower()
    print(f"{'ID':>16}  {'종류':<4} {'안읽음':>6}  제목")
    print("-" * 72)
    for row in rows:
        if keyword and keyword not in row["title"].lower():
            continue
        handle = f" (@{row['username']})" if row["username"] else ""
        print(f"{row['id']:>16}  {row['kind']:<4} {row['unread']:>6}  {row['title']}{handle}")
    print("\n.env 의 DIGEST_CHATS 에 위 ID 를 쉼표로 넣으세요. 예) DIGEST_CHATS=-1001234567890")
    return 0


async def _resolve_chats(cfg: Config, args, client):
    chats = getattr(args, "chat", None) or cfg.chats
    if not chats:
        raise ConfigError(
            "요약할 방이 없습니다. .env 의 DIGEST_CHATS 를 채우거나 --chat 으로 지정하세요. "
            "(`python -m tgdigest chats` 로 ID 확인)"
        )
    resolved = []
    for spec in chats:
        try:
            entity = await resolve_entity(client, spec)
        except LookupError as exc:
            _eprint(f"[건너뜀] {exc}")
            continue
        resolved.append(entity)
    return resolved


async def cmd_collect(cfg: Config, args) -> int:
    """새 메시지를 모아 Claude Code가 요약할 작업 파일을 만든다(API 호출 없음)."""
    since_arg = parse_since(args.since)
    state = State(cfg.state_path)
    out = Path(cfg.pending_dir)
    client = await _connected(cfg)
    made = 0
    try:
        for entity in await _resolve_chats(cfg, args, client):
            title = tl_utils.get_display_name(entity) or "?"
            chat_key = str(tl_utils.get_peer_id(entity))
            min_id = state.last_message_id(chat_key)
            since = None if min_id else (since_arg or parse_since(DEFAULT_SINCE))
            messages = await fetch_messages(
                client, entity, min_id=min_id, since=since, limit=args.limit
            )
            if not messages:
                _eprint(f"[{title}] 새 메시지 없음")
                continue
            if args.limit and len(messages) >= args.limit:
                _eprint(f"[{title}] 경고: --limit({args.limit})에 걸려 #{messages[0].id} 이전은 빠집니다.")
            work = pending.write_batch(out, chat_key, title, messages)
            made += 1
            print(f"[{title}] 메시지 {len(messages)}개 → {work}")
    finally:
        await client.disconnect()
    if not made:
        print("요약할 새 메시지가 없습니다.")
    return 0


async def cmd_send(cfg: Config, args) -> int:
    """작성된 요약을 검증·전송하고, 성공한 방만 체크포인트를 전진시킨다."""
    out = Path(cfg.pending_dir)
    batches = pending.list_batches(out)
    if not batches:
        print("보낼 요약이 없습니다.")
        return 0

    state = State(cfg.state_path)
    output = args.output or cfg.output
    target = args.target or cfg.target
    client = await _connected(cfg) if output == "telegram" else None
    failures = 0
    try:
        for batch in batches:
            _, _, summary_path = pending.paths(out, batch.key)
            if not summary_path.exists():
                _eprint(f"[{batch.title}] 요약 파일이 없습니다: {summary_path}")
                failures += 1
                continue
            body = summary_path.read_text(encoding="utf-8").strip()
            bad = pending.invalid_citations(body, batch)
            if bad:
                _eprint(f"[{batch.title}] 원문에 없는 메시지 번호를 인용했습니다: {bad} — 전송 중단, 요약을 고치세요.")
                failures += 1
                continue
            digest = batch.header + body
            if output == "telegram":
                await send_digest(client, target, digest)
                print(f"[{batch.title}] 텔레그램({target})으로 전송")
            elif output == "file":
                d = Path(cfg.out_dir)
                d.mkdir(parents=True, exist_ok=True)
                path = d / f"{datetime.now(timezone.utc).astimezone(KST):%Y%m%d-%H%M}-{batch.key}.md"
                path.write_text(digest, encoding="utf-8")
                print(f"[{batch.title}] 저장: {path}")
            else:
                print(digest)
            state.update(batch.chat_key, batch.last_id, batch.title)
            state.save()
            pending.clear(out, batch)
    finally:
        if client:
            await client.disconnect()
    return 1 if failures else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m tgdigest",
        description="텔레그램 투자방의 밀린 메시지를 Claude로 요약합니다.",
    )
    parser.add_argument("--env", help=".env 파일 경로 (기본: ./.env)")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("login", help="텔레그램 최초 로그인 (1회만)")

    chats = sub.add_parser("chats", help="참여 중인 그룹/채널 ID 목록 보기")
    chats.add_argument("--search", help="제목에 이 문자열이 들어간 방만 표시")

    collect = sub.add_parser("collect", help="새 메시지를 모아 요약 작업 파일 생성")
    collect.add_argument("--chat", action="append", help="방 ID/@유저네임/제목 (여러 번 지정 가능)")
    collect.add_argument("--since", help="체크포인트가 없을 때 가져올 기간. 예: 3d, 12h")
    collect.add_argument("--limit", type=int, default=1000, help="방당 최대 메시지 수 (기본 1000)")

    send = sub.add_parser("send", help="작성된 요약을 검증 후 전송하고 체크포인트 갱신")
    send.add_argument("--output", choices=["telegram", "stdout", "file"], help=".env 설정 덮어쓰기")
    send.add_argument("--target", help="output=telegram 일 때 받을 대상 (기본: me)")

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    handlers = {
        "login": cmd_login,
        "chats": cmd_chats,
        "collect": cmd_collect,
        "send": cmd_send,
    }
    try:
        cfg = load_config(args.env)
        return asyncio.run(handlers[args.command](cfg, args))
    except ConfigError as exc:
        _eprint(f"설정 오류: {exc}")
        return 2
    except ValueError as exc:
        _eprint(f"입력 오류: {exc}")
        return 2
    except KeyboardInterrupt:
        _eprint("중단했습니다.")
        return 130
