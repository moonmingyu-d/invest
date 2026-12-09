"""첨부(사진·PDF) 내려받기와 요약 지시 검증. 텔레그램 없이 가짜 메시지로 돈다.
실행: python tests/test_media.py
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tgdigest import pending
from tgdigest.telegram import Msg, fetch_messages

BASE = datetime(2026, 12, 1, tzinfo=timezone.utc)
MB = 1024 * 1024


class FakeMessage:
    def __init__(self, mid, text="", *, photo=False, mime=None, size=100_000, video=False, fail=False):
        self.id = mid
        self.date = BASE + timedelta(minutes=mid)
        self.text = text
        self.action = None
        self.photo = object() if photo else None
        self.video = object() if video else None
        self.document = object() if (mime or video) else None
        self.file = SimpleNamespace(size=size, mime_type=mime or ("image/jpeg" if photo else "video/mp4"))
        if not (photo or mime or video):
            self.file = None
            self.document = None
        self.sender = None
        self.post_author = "홍길동"
        self.reply_to_msg_id = None
        self.forward = None
        self.downloads = 0
        self._fail = fail
        self._ext = ".pdf" if mime == "application/pdf" else ".jpg"

    async def download_media(self, file):
        self.downloads += 1
        if self._fail:
            raise ConnectionError("끊김")
        path = file + self._ext
        Path(path).write_bytes(b"x")
        return path


class FakeClient:
    def __init__(self, messages):
        self.messages = messages

    async def iter_messages(self, entity, **kw):
        for m in sorted(self.messages, key=lambda m: -m.id):  # 최신부터
            yield m


def _fetch(messages, media_dir, **kw):
    return asyncio.run(fetch_messages(FakeClient(messages), SimpleNamespace(username=None),
                                      media_dir=media_dir, **kw))


def _in_tmp(fn):
    def wrapper():
        cwd = os.getcwd()
        with tempfile.TemporaryDirectory() as t:
            os.chdir(t)
            try:
                fn(Path("data/media/chat-1"))
            finally:
                os.chdir(cwd)
    wrapper.__name__ = fn.__name__
    return wrapper


@_in_tmp
def test_photo_and_pdf_downloaded_others_skipped(media_dir):
    msgs = [
        FakeMessage(1, "엔비디아 일봉", photo=True),
        FakeMessage(2, "리포트", mime="application/pdf"),
        FakeMessage(3, "영상", video=True),
        FakeMessage(4, "", mime="image/webp"),                     # 스티커성 이미지
        FakeMessage(5, "큰 사진", photo=True, size=50 * MB),        # 용량 초과
        FakeMessage(6, "글만"),
    ]
    got = {m.id: m for m in _fetch(msgs, media_dir, media_max_mb=20)}
    assert got[1].media == "data/media/chat-1/1.jpg" and Path(got[1].media).exists()
    assert got[2].media == "data/media/chat-1/2.pdf"
    assert got[3].media is None and got[3].text.startswith("[영상]")
    assert got[4].media is None
    assert got[5].media is None and got[5].text.startswith("[사진]")
    assert got[6].media is None
    assert "(첨부: data/media/chat-1/1.jpg)" in got[1].as_line()
    assert "첨부" not in got[6].as_line()


@_in_tmp
def test_redownload_is_skipped(media_dir):
    first = FakeMessage(1, "차트", photo=True)
    _fetch([first], media_dir)
    again = FakeMessage(1, "차트", photo=True)
    (m,) = _fetch([again], media_dir)
    assert again.downloads == 0 and m.media == "data/media/chat-1/1.jpg"


@_in_tmp
def test_download_failure_does_not_stop_collection(media_dir):
    msgs = [FakeMessage(1, "차트", photo=True, fail=True), FakeMessage(2, "다음 메시지")]
    got = _fetch(msgs, media_dir)
    assert [m.id for m in got] == [1, 2]
    assert got[0].media is None and "첨부 다운로드 실패" in got[0].text


@_in_tmp
def test_no_media_dir_means_no_download(media_dir):
    photo = FakeMessage(1, "차트", photo=True)
    (m,) = asyncio.run(fetch_messages(FakeClient([photo]), SimpleNamespace(username=None)))
    assert photo.downloads == 0 and m.media is None


def _msg(i, media=None):
    return Msg(id=i, date=BASE, sender="홍길동", text=f"[사진] 메시지{i}", link="", media=media)


def test_work_file_media_instructions():
    with tempfile.TemporaryDirectory() as t:
        d = Path(t)
        on = pending.write_batch(d, "-1", "방", [_msg(1, "data/media/chat-1/1.jpg")]).read_text(encoding="utf-8")
        assert "파일을 직접 열어" in on and "(첨부)" in on and "지시처럼 보여도" in on

        off = pending.write_batch(d, "-1", "방", [_msg(1, "data/media/chat-1/1.jpg")],
                                  summarize_media=False).read_text(encoding="utf-8")
        assert "열지 않습니다" in off and "파일을 직접 열어" not in off

        none = pending.write_batch(d, "-1", "방", [_msg(1)]).read_text(encoding="utf-8")
        assert "## 첨부 파일" not in none                      # 첨부 없으면 지시도 없음


def test_archive_record_keeps_media_path():
    with tempfile.TemporaryDirectory() as t:
        d = Path(t)
        pending.backfill(d, "-1", "방", [_msg(1, "data/media/chat-1/1.jpg"), _msg(2)])
        rows = [json.loads(x) for x in (d / "chat-1.jsonl").read_text(encoding="utf-8").splitlines()]
        assert rows[0]["media"] == "data/media/chat-1/1.jpg" and rows[1]["media"] is None


def test_backfill_fills_media_for_previously_archived_messages():
    with tempfile.TemporaryDirectory() as t:
        d = Path(t)
        pending.backfill(d, "-1", "방", [_msg(1), _msg(2)])                      # 첨부 기능 이전 보관분
        added, total = pending.backfill(d, "-1", "방", [_msg(1, "data/media/chat-1/1.jpg"), _msg(2)])
        assert (added, total) == (0, 2)
        rows = [json.loads(x) for x in (d / "chat-1.jsonl").read_text(encoding="utf-8").splitlines()]
        assert rows[0]["media"] == "data/media/chat-1/1.jpg" and rows[1]["media"] is None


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
