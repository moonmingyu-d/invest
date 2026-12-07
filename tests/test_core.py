"""네트워크 없이 돌아가는 기본 검증. 실행: python tests/test_core.py"""

from __future__ import annotations

import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tgdigest.state import State
from tgdigest.telegram import Msg, parse_since, split_for_telegram, transcript


def _msg(i: int, text: str) -> Msg:
    return Msg(
        id=i,
        date=datetime(2026, 9, 1, 3, 0, tzinfo=timezone.utc) + timedelta(minutes=i),
        sender="홍길동",
        text=text,
        link=f"https://t.me/c/123/{i}",
    )


def test_parse_since():
    now = datetime.now(timezone.utc)
    assert parse_since(None) is None
    assert timedelta(days=2, hours=23) < now - parse_since("3d") < timedelta(days=3, hours=1)
    assert timedelta(hours=11) < now - parse_since("12h") < timedelta(hours=13)
    assert parse_since("2026-09-01").astimezone(timezone.utc).year == 2026
    for bad in ("어제", "3주", ""):
        try:
            if bad:
                parse_since(bad)
                raise AssertionError(f"{bad!r} 는 거부되어야 함")
        except ValueError:
            pass


def test_split_for_telegram():
    text = "\n".join(f"{i}번 줄 {'가' * 50}" for i in range(400))
    chunks = split_for_telegram(text, limit=1000)
    assert len(chunks) > 1
    assert all(len(c) <= 1000 for c in chunks), [len(c) for c in chunks]
    # 줄이 유실되지 않아야 한다.
    assert "399번 줄" in chunks[-1]

    long_line = "가" * 2500
    chunks = split_for_telegram(long_line, limit=1000)
    assert all(len(c) <= 1000 for c in chunks)
    assert sum(len(c) for c in chunks) == 2500


def test_message_line():
    m = _msg(1234, "삼성전자 목표가 9만원")
    m.reply_to = 1200
    m.forwarded_from = "리서치방"
    line = m.as_line()
    assert line.startswith("[#1234 |")
    assert "전달:리서치방" in line and "→#1200" in line
    assert line.endswith("삼성전자 목표가 9만원")


def test_state_roundtrip():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "state.json"
        state = State(path)
        assert state.last_message_id("-100123") == 0
        state.update("-100123", 4567, "투자방")
        state.save()
        assert State(path).last_message_id("-100123") == 4567

        path.write_text("{깨진 json", encoding="utf-8")
        assert State(path).last_message_id("-100123") == 0  # 깨져도 죽지 않는다




def test_transcript_order():
    messages = [_msg(i, f"m{i}") for i in range(3)]
    assert transcript(messages).count("\n") == 2
    assert transcript(messages).index("m0") < transcript(messages).index("m2")


def main() -> int:
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    failed = 0
    for test in tests:
        try:
            test()
            print(f"  PASS  {test.__name__}")
        except Exception as exc:  # noqa: BLE001 - 테스트 러너
            failed += 1
            print(f"  FAIL  {test.__name__}: {type(exc).__name__}: {exc}")
    print(f"\n{len(tests) - failed}/{len(tests)} 통과")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
