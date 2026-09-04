"""네트워크 없이 돌아가는 기본 검증. 실행: python tests/test_core.py"""

from __future__ import annotations

import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tgdigest import summarize as summ
from tgdigest.config import Config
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


def test_chunking():
    messages = [_msg(i, "가" * 100) for i in range(50)]
    chunks = summ._chunk_by_chars(messages, max_chars=500)
    assert len(chunks) > 1
    assert sum(len(c) for c in chunks) == 50  # 유실 없음
    assert [m.id for c in chunks for m in c] == [m.id for m in messages]  # 순서 유지


class _FakeUsage:
    def __init__(self):
        self.input_tokens = 100
        self.output_tokens = 20


class _FakeBlock:
    type = "text"

    def __init__(self, text):
        self.text = text


class _FakeMessage:
    def __init__(self, text):
        self.content = [_FakeBlock(text)]
        self.usage = _FakeUsage()
        self.model = "claude-opus-5"
        self.stop_reason = "end_turn"
        self.stop_details = None


class _FakeStream:
    def __init__(self, text):
        self._text = text

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get_final_message(self):
        return _FakeMessage(self._text)


class _FakeClient:
    """Claude SDK 대역. 호출 인자를 기록해 요청 형태를 검증한다."""

    def __init__(self, token_count: int):
        self.token_count = token_count
        self.calls: list[dict] = []
        self.messages = self
        self.beta = self

    def count_tokens(self, **kwargs):
        return type("R", (), {"input_tokens": self.token_count})()

    def stream(self, **kwargs):
        self.calls.append(kwargs)
        return _FakeStream(f"## 한눈에 보기\n- 요약 {len(self.calls)} [#1]")


def _cfg() -> Config:
    return Config(api_id=1, api_hash="x", session="data/anon", anthropic_api_key="test")


def test_summarize_single_pass():
    client = _FakeClient(token_count=1000)
    messages = [_msg(i, "테스트 메시지") for i in range(5)]
    text, usage = summ.summarize(_cfg(), "투자방", messages, client=client)

    assert usage.calls == 1 and usage.input_tokens == 100
    assert "요약 1" in text
    call = client.calls[0]
    assert call["model"] == "claude-opus-5"
    assert call["fallbacks"] == "default"
    assert "server-side-fallback-2026-07-01" in call["betas"]
    assert "[#0]" not in call["system"] and "절대 규칙" in call["system"]
    user = call["messages"][0]["content"]
    assert "방 이름: 투자방" in user and "[#4 |" in user


def test_summarize_map_reduce():
    # 토큰 수를 한도보다 크게 보고해서 분할 경로를 태운다.
    client = _FakeClient(token_count=summ.MAX_CHUNK_TOKENS * 3)
    messages = [_msg(i, "가" * 200) for i in range(60)]
    text, usage = summ.summarize(_cfg(), "투자방", messages, client=client)

    assert usage.calls >= 3  # 부분 요약 N개 + 병합 1회
    assert "요약" in text
    merge_call = client.calls[-1]
    assert "부분 요약" in merge_call["messages"][0]["content"]
    assert "합치세요" in merge_call["system"]


def test_usage_cost():
    usage = summ.Usage(input_tokens=1_000_000, output_tokens=100_000, calls=1)
    assert abs(usage.cost_usd("claude-opus-5") - 7.5) < 1e-9
    assert usage.cost_usd("unknown-model") is None
    assert "약 $7.500" in usage.describe("claude-opus-5")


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
    os.environ.setdefault("ANTHROPIC_API_KEY", "test")
    sys.exit(main())
