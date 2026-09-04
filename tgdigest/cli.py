"""커맨드라인 진입점: login / chats / run."""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import datetime, timezone
from pathlib import Path

from telethon import utils as tl_utils

from .config import Config, ConfigError, load_config
from .state import State
from .summarize import SummarizeError, build_client as build_claude, summarize
from .telegram import (
    KST,
    build_client,
    fetch_messages,
    list_groups,
    parse_since,
    resolve_entity,
    send_digest,
    transcript,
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


def _render(chat_title: str, messages, body: str) -> str:
    start = messages[0].date.astimezone(KST)
    end = messages[-1].date.astimezone(KST)
    header = (
        f"📊 {chat_title}\n"
        f"{start:%m/%d %H:%M} ~ {end:%m/%d %H:%M} (KST) · 메시지 {len(messages)}개\n"
        f"{'=' * 40}\n\n"
    )
    return header + body


async def cmd_run(cfg: Config, args) -> int:
    chats = args.chat or cfg.chats
    if not chats:
        raise ConfigError(
            "요약할 방이 없습니다. .env 의 DIGEST_CHATS 를 채우거나 --chat 으로 지정하세요. "
            "(`python -m tgdigest chats` 로 ID 확인)"
        )

    output = args.output or cfg.output
    if args.model:
        cfg.model = args.model
    if args.effort:
        cfg.effort = args.effort
    since_arg = parse_since(args.since)  # 자격증명을 확인하기 전에 입력부터 검증한다
    if not args.dry_run:
        cfg.require_anthropic()

    state = State(cfg.state_path)
    client = await _connected(cfg)
    claude = None if args.dry_run else build_claude(cfg)
    failures = 0

    try:
        for spec in chats:
            try:
                entity = await resolve_entity(client, spec)
            except LookupError as exc:
                _eprint(f"[건너뜀] {exc}")
                failures += 1
                continue

            chat_title = tl_utils.get_display_name(entity) or str(spec)
            chat_key = str(tl_utils.get_peer_id(entity))
            min_id = 0 if args.all else state.last_message_id(chat_key)

            # 체크포인트가 있으면 그 이후 전부, 없으면 기간(--since)으로 자른다.
            since = None if min_id else (since_arg or parse_since(DEFAULT_SINCE))

            messages = await fetch_messages(
                client, entity, min_id=min_id, since=since, limit=args.limit
            )
            if not messages:
                _eprint(f"[{chat_title}] 새 메시지가 없습니다.")
                continue

            _eprint(f"[{chat_title}] 메시지 {len(messages)}개 수집 (#{messages[0].id} ~ #{messages[-1].id})")
            if args.limit and len(messages) >= args.limit:
                # 상한에 걸리면 '최신 N개'만 남으므로 그 이전 구간은 요약에서 빠진다.
                _eprint(
                    f"[{chat_title}] 경고: --limit({args.limit})에 걸렸습니다. "
                    f"#{messages[0].id} 이전 메시지는 이번 요약에서 빠집니다. "
                    "--limit 을 늘리거나 더 자주 실행하세요."
                )

            if args.dry_run:
                print(_render(chat_title, messages, transcript(messages)))
                continue

            try:
                body, usage = summarize(cfg, chat_title, messages, client=claude)
            except SummarizeError as exc:
                _eprint(f"[{chat_title}] 요약 실패: {exc}")
                failures += 1
                continue

            _eprint(f"[{chat_title}] {usage.describe(cfg.model)}")
            digest = _render(chat_title, messages, body)

            if output == "telegram":
                await send_digest(client, args.target or cfg.target, digest)
                _eprint(f"[{chat_title}] 요약을 텔레그램({args.target or cfg.target})으로 보냈습니다.")
            elif output == "file":
                out_dir = Path(cfg.out_dir)
                out_dir.mkdir(parents=True, exist_ok=True)
                stamp = datetime.now(timezone.utc).astimezone(KST).strftime("%Y%m%d-%H%M")
                safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in chat_title)[:40]
                path = out_dir / f"{stamp}-{safe}.md"
                path.write_text(digest, encoding="utf-8")
                _eprint(f"[{chat_title}] 저장: {path}")
            else:
                print(digest)

            if not args.no_state:
                state.update(chat_key, messages[-1].id, chat_title)
                state.save()
    finally:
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

    run = sub.add_parser("run", help="새 메시지를 요약")
    run.add_argument("--chat", action="append", help="방 ID/@유저네임/제목 (여러 번 지정 가능)")
    run.add_argument("--since", help="체크포인트가 없을 때 가져올 기간. 예: 3d, 12h, 2026-09-01")
    run.add_argument("--limit", type=int, default=1000, help="방당 최대 메시지 수 (기본 1000)")
    run.add_argument("--all", action="store_true", help="체크포인트를 무시하고 --since 기준으로 다시 읽기")
    run.add_argument("--model", help="이번 실행만 다른 모델 사용 (예: claude-sonnet-5)")
    run.add_argument(
        "--effort",
        choices=["low", "medium", "high", "xhigh", "max"],
        help="같은 모델 내에서 사고 깊이/비용 조절 (기본 high). 모델을 낮추기 전에 먼저 시도해 보세요",
    )
    run.add_argument("--output", choices=["telegram", "stdout", "file"], help=".env 설정 덮어쓰기")
    run.add_argument("--target", help="output=telegram 일 때 받을 대상 (기본: me = 저장한 메시지)")
    run.add_argument("--dry-run", action="store_true", help="Claude 호출 없이 수집된 원문만 출력 (비용 0)")
    run.add_argument("--no-state", action="store_true", help="체크포인트를 저장하지 않음")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    handlers = {"login": cmd_login, "chats": cmd_chats, "run": cmd_run}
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
