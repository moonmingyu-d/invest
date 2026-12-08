"""collect → 요약 → send 흐름 검증. 텔레그램/네트워크 없이 돈다.
실행: python tests/test_pending.py
"""

from __future__ import annotations

import asyncio
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tgdigest import pending
from tgdigest.cli import cmd_send
from tgdigest.config import Config
from tgdigest.state import State
from tgdigest.telegram import Msg


def _msgs(ids):
    base = datetime(2026, 9, 1, tzinfo=timezone.utc)
    return [Msg(id=i, date=base + timedelta(minutes=n), sender="홍길동", text=f"메시지{i}", link="")
            for n, i in enumerate(ids)]


def _cfg(tmp: Path) -> Config:
    return Config(api_id=1, api_hash="x", session=str(tmp / "s"), output="file",
                  out_dir=str(tmp / "out"), state_path=str(tmp / "state.json"),
                  pending_dir=str(tmp / "pending"), archive_dir=str(tmp / "archive"))


def test_write_batch_contents():
    with tempfile.TemporaryDirectory() as t:
        d = Path(t)
        work = pending.write_batch(d, "-1001234", "투자방", _msgs([10, 11, 12]))
        text = work.read_text(encoding="utf-8")
        assert "절대 규칙" in text                       # 요약 규칙 포함
        assert "chat-1001234.summary.md" in text         # 저장할 파일명 안내
        assert "[#12 |" in text and "메시지12" in text   # 원문 포함
        (batch,) = pending.list_batches(d)
        assert (batch.first_id, batch.last_id, batch.count) == (10, 12, 3)


def test_recollect_invalidates_old_summary():
    with tempfile.TemporaryDirectory() as t:
        d = Path(t)
        pending.write_batch(d, "-1", "방", _msgs([1, 2]))
        _, _, summary = pending.paths(d, "chat-1")
        summary.write_text("오래된 요약 [#1]", encoding="utf-8")
        pending.write_batch(d, "-1", "방", _msgs([1, 2, 3]))
        assert not summary.exists(), "원문이 바뀌었는데 이전 요약이 남아 있음"


def test_invalid_citation_detection():
    with tempfile.TemporaryDirectory() as t:
        d = Path(t)
        pending.write_batch(d, "-1", "방", _msgs([100, 101]))
        (batch,) = pending.list_batches(d)
        assert pending.invalid_citations("정상 [#100, #101]", batch) == []
        assert pending.invalid_citations("지어냄 [#100, #999]", batch) == [999]


def _send(cfg):
    args = SimpleNamespace(output=None, target=None)
    return asyncio.run(cmd_send(cfg, args))


def test_send_success_advances_checkpoint():
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t); cfg = _cfg(tmp)
        pending.write_batch(Path(cfg.pending_dir), "-1", "투자방", _msgs([5, 6, 7]))
        _, _, summary = pending.paths(Path(cfg.pending_dir), "chat-1")
        summary.write_text("## 한눈에 보기\n- 요약 [#6]", encoding="utf-8")

        assert _send(cfg) == 0
        assert State(cfg.state_path).last_message_id("-1") == 7
        outs = list(Path(cfg.out_dir).glob("*.md"))
        assert len(outs) == 1 and "📊 투자방" in outs[0].read_text(encoding="utf-8")
        assert pending.list_batches(Path(cfg.pending_dir)) == []  # 작업 파일 정리


def test_send_blocks_hallucinated_citation():
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t); cfg = _cfg(tmp)
        pending.write_batch(Path(cfg.pending_dir), "-1", "투자방", _msgs([5, 6]))
        _, _, summary = pending.paths(Path(cfg.pending_dir), "chat-1")
        summary.write_text("- 없는 근거 [#4242]", encoding="utf-8")

        assert _send(cfg) == 1
        assert State(cfg.state_path).last_message_id("-1") == 0, "실패했는데 체크포인트가 움직임"
        assert not Path(cfg.out_dir).exists()
        assert len(pending.list_batches(Path(cfg.pending_dir))) == 1  # 다시 고칠 수 있게 보존


def test_send_missing_summary_keeps_batch():
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t); cfg = _cfg(tmp)
        pending.write_batch(Path(cfg.pending_dir), "-1", "투자방", _msgs([5]))
        assert _send(cfg) == 1
        assert State(cfg.state_path).last_message_id("-1") == 0
        assert len(pending.list_batches(Path(cfg.pending_dir))) == 1

def test_send_stdout_prints_archives_and_advances():
    import contextlib, io
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t); cfg = _cfg(tmp); cfg.output = "stdout"
        pending.write_batch(Path(cfg.pending_dir), "-1", "투자방", _msgs([5, 6]))
        _, _, summary = pending.paths(Path(cfg.pending_dir), "chat-1")
        summary.write_text("- 핵심 [#6]", encoding="utf-8")

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            assert _send(cfg) == 0
        out = buf.getvalue()
        assert "📊 투자방" in out and "핵심 [#6]" in out          # 채팅에 올릴 본문 출력
        assert len(list(Path(cfg.out_dir).glob("*.md"))) == 1     # 기록 보관
        assert State(cfg.state_path).last_message_id("-1") == 6

def test_raw_messages_archived_across_runs():
    import json
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t); cfg = _cfg(tmp)
        for ids in ([5, 6], [7, 8, 9]):  # 두 번의 요약
            pending.write_batch(Path(cfg.pending_dir), "-1", "투자방", _msgs(ids))
            _, _, summary = pending.paths(Path(cfg.pending_dir), "chat-1")
            summary.write_text(f"- 요약 [#{ids[0]}]", encoding="utf-8")
            assert _send(cfg) == 0

        lines = (Path(cfg.archive_dir) / "chat-1.jsonl").read_text(encoding="utf-8").splitlines()
        records = [json.loads(line) for line in lines]
        assert [r["id"] for r in records] == [5, 6, 7, 8, 9]   # 이어 붙여짐, 순서 유지
        assert len(list(Path(cfg.out_dir).glob("*.md"))) == 2    # 같은 분에 두 번 요약해도 기록이 안 덮임
        assert records[0]["chat_title"] == "투자방" and records[0]["text"] == "메시지5"
        assert records[0]["date"].startswith("2026-09-01")
        assert not list(Path(cfg.pending_dir).glob("*.jsonl"))   # 작업용 사본은 정리


def test_failed_send_does_not_archive():
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t); cfg = _cfg(tmp)
        pending.write_batch(Path(cfg.pending_dir), "-1", "투자방", _msgs([5]))
        _, _, summary = pending.paths(Path(cfg.pending_dir), "chat-1")
        summary.write_text("- 지어냄 [#999]", encoding="utf-8")
        assert _send(cfg) == 1
        assert not (Path(cfg.archive_dir) / "chat-1.jsonl").exists()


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
