"""방 선택(제목 키워드 자동 포함) 검증. 텔레그램 없이 돈다.
실행: python tests/test_chats.py
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tgdigest import cli
from tgdigest.config import Config, ConfigError
from tgdigest.telegram import matches_keywords

ROWS = [
    {"id": -1001, "title": "[리서치] 9월 스터디", "entity": "E1"},
    {"id": -1002, "title": "[리서치] 10월 스터디", "entity": "E2"},
    {"id": -1003, "title": "가족 단톡", "entity": "E3"},
    {"id": -1004, "title": "미국주식 Research", "entity": "E4"},
]


def _run(cfg, chat=None, rows=ROWS, explicit_map=None):
    async def fake_list_groups(client):
        return rows

    async def fake_resolve(client, spec):
        if explicit_map and spec in explicit_map:
            return explicit_map[spec]
        raise LookupError(f"{spec} 없음")

    orig = cli.list_groups, cli.resolve_entity, cli.tl_utils.get_peer_id
    cli.list_groups, cli.resolve_entity = fake_list_groups, fake_resolve
    cli.tl_utils.get_peer_id = lambda e: {"E1": -1001, "E3": -1003}[e]
    try:
        return asyncio.run(cli._resolve_chats(cfg, SimpleNamespace(chat=chat), None))
    finally:
        cli.list_groups, cli.resolve_entity, cli.tl_utils.get_peer_id = orig


def _cfg(**kw) -> Config:
    return Config(api_id=1, api_hash="x", session="s", **kw)


def test_matches_keywords():
    assert matches_keywords("[리서치] 9월 스터디", ["리서치"])
    assert matches_keywords("미국주식 Research", ["research"])       # 대소문자 무시
    assert matches_keywords("미국 주식 방", ["미국주식"])              # 띄어쓰기 무시
    assert not matches_keywords("가족 단톡", ["리서치", "주식"])
    assert not matches_keywords("아무 방", [])
    assert not matches_keywords("아무 방", ["  "])                    # 빈 키워드는 전부 매칭 금지


def test_keyword_picks_all_matching_rooms_including_new_ones():
    got = _run(_cfg(chat_keywords=["리서치"]))
    assert got == ["E1", "E2"]
    # 새 방이 생기면 설정 변경 없이 다음 실행에 포함된다
    rows = ROWS + [{"id": -1005, "title": "[리서치] 11월 스터디", "entity": "E5"}]
    assert _run(_cfg(chat_keywords=["리서치"]), rows=rows) == ["E1", "E2", "E5"]


def test_ids_and_keywords_combine_without_duplicates():
    got = _run(_cfg(chats=["-1001", "-1003"], chat_keywords=["리서치"]),
               explicit_map={"-1001": "E1", "-1003": "E3"})
    assert got == ["E1", "E3", "E2"]


def test_explicit_chat_flag_ignores_keywords():
    got = _run(_cfg(chat_keywords=["리서치"]), chat=["-1003"], explicit_map={"-1003": "E3"})
    assert got == ["E3"]


def test_nothing_configured_is_an_error():
    try:
        _run(_cfg())
    except ConfigError as exc:
        assert "DIGEST_CHAT_KEYWORDS" in str(exc)
    else:
        raise AssertionError("설정이 비었는데 통과함")


def main() -> int:
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    failed = 0
    for test in tests:
        try:
            test(); print(f"  PASS  {test.__name__}")
        except Exception as exc:  # noqa: BLE001
            failed += 1; print(f"  FAIL  {test.__name__}: {type(exc).__name__}: {exc}")
    print(f"\n{len(tests) - failed}/{len(tests)} 통과")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
