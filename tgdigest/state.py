"""방별로 '어디까지 읽었는지'를 기록해서 다음 실행 때 중복 요약을 피한다."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path


class State:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._data: dict = {}
        if self.path.exists():
            try:
                self._data = json.loads(self.path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                # 파일이 깨졌으면 체크포인트만 잃고 계속 진행한다(전체 재요약).
                self._data = {}

    def last_message_id(self, chat_key: str) -> int:
        entry = self._data.get(str(chat_key)) or {}
        return int(entry.get("last_message_id", 0))

    def update(self, chat_key: str, last_message_id: int, title: str = "") -> None:
        self._data[str(chat_key)] = {
            "title": title,
            "last_message_id": int(last_message_id),
            "last_run": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(
            json.dumps(self._data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        tmp.replace(self.path)
