# invest — 텔레그램 투자방 요약기

며칠 못 보는 사이 200개씩 쌓이는 텔레그램 투자 단체방에서 **새로 온 메시지만** 골라
요약해 **Claude 채팅에 올려 줍니다.** 원할 때 "요약해줘"라고 하면 됩니다.

- **흐름:** "요약해줘" → `collect`(새 메시지 수집) → Claude가 직접 요약 → `send`(검증) → 채팅 게시
- **지식 축적:** 매 회차 방에서 나온 종목·출처·테마를 `data/knowledge/` 에 쌓습니다(아래 "앞으로의 계획").
- **비용:** 별도 API 과금 없음. Claude 플랜 사용량만 소모합니다.
- **실행 위치:** 내 컴퓨터 (Claude 데스크톱 앱에서 이 폴더로 Claude Code 실행)
- 요약의 모든 항목에 **원문 메시지 번호(`#1234`)** 가 붙어 바로 원문을 확인할 수 있습니다.

> **왜 내 컴퓨터인가:** Claude Code 클라우드 환경에서는 텔레그램 서버와의 통신이 막혀
> 있는 것을 실측으로 확인했습니다. 가민처럼 HTTPS 도메인 하나로 끝나는 API와 달리,
> 텔레그램 계정 접속(MTProto)은 서버 IP에 자체 프로토콜로 직접 붙기 때문입니다.

> **주의**
> - `data/` 폴더와 `.env` 에는 **로그인 정보와 대화 원문**이 들어갑니다. 절대 공유·커밋하지 마세요 (`.gitignore` 처리됨).
> - 너무 잦은 실행은 텔레그램이 일시적으로 요청을 제한(FloodWait)할 수 있습니다. 하루 1~3회면 충분합니다.

---

## 설정 (처음 한 번)

### 1. 설치

**Windows는 PowerShell**을 쓰세요(시작 메뉴에서 "PowerShell" 검색). 먼저 필요한 프로그램이 있는지 확인합니다.

```powershell
git --version
python --version
```

- `git` 을 찾을 수 없다고 나오면: https://git-scm.com/download/win 에서 설치
- `python` 을 찾을 수 없거나 Microsoft Store가 열리면: https://www.python.org/downloads/ 에서 설치.
  설치 첫 화면의 **"Add python.exe to PATH"** 를 꼭 체크하세요.
- 설치 후에는 **PowerShell 창을 닫았다가 새로 열어야** 인식됩니다.

둘 다 버전이 나오면 설치합니다.

**Windows (PowerShell)**
```powershell
git clone https://github.com/moonmingyu-d/invest.git
cd invest
git checkout claude/telegram-investment-summary-jwwg57

python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

**맥 / 리눅스**
```bash
git clone https://github.com/moonmingyu-d/invest.git
cd invest
git checkout claude/telegram-investment-summary-jwwg57

python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

아래 명령들은 맥/리눅스 기준(`.venv/bin/python`)으로 적었습니다.
**Windows에서는 `.venv/bin/python` 을 `.venv\Scripts\python` 으로 바꿔서** 입력하세요.

### 2. 텔레그램 API 발급

1. https://my.telegram.org 에 로그인 → **API development tools**
2. 앱 이름은 아무거나 넣고 생성 → `api_id`, `api_hash` 확인

### 3. `.env` 작성

```bash
cp .env.example .env
```

편집기로 열어 `TELEGRAM_API_ID`, `TELEGRAM_API_HASH` 를 채웁니다. `DIGEST_CHATS` 는 5번에서 채웁니다.

### 4. 텔레그램 로그인 (한 번만)

```bash
.venv/bin/python -m tgdigest login
```

전화번호 → 텔레그램 앱으로 온 인증코드 → (2단계 인증을 켜뒀다면 비밀번호) 순으로 입력합니다.
`data/anon.session` 이 생기면 성공이고, 이후로는 다시 묻지 않습니다.

### 5. 요약할 방 고르기

`.env` 를 열어(`notepad .env`) 둘 중 편한 방식으로 채웁니다.

**제목 키워드 (권장)** — 제목에 공통으로 들어가는 단어를 넣으면, 실행할 때마다 그 단어가
들어간 방을 전부 찾습니다. **같은 이름 패턴의 방이 새로 생겨도 설정을 고칠 필요가 없습니다.**
띄어쓰기·대소문자 차이는 무시하고, 여러 개면 쉼표로 구분합니다.

```
DIGEST_CHAT_KEYWORDS=리서치,미국주식
```

**방 ID 직접 지정** — 특정 방만 고정으로 넣고 싶을 때. 키워드와 함께 써도 됩니다.

```
DIGEST_CHATS=-1001234567890
```

저장한 뒤 다시 목록을 보면 요약 대상에 포함되는 방에 **★** 가 붙습니다.
엉뚱한 방(예: 키워드가 우연히 들어간 잡담방)이 걸리지 않았는지 꼭 확인하세요.

```bash
.venv/bin/python -m tgdigest chats
```

### 6. 손으로 한 번 확인

```bash
.venv/bin/python -m tgdigest collect --since 3d
```

`data/pending/chat....md` 작업 파일이 생기면 정상입니다. 열어 보면 요약 규칙과 대화 원문이 들어 있습니다.

### 7. 요약 받기

Claude 데스크톱 앱에서 **Claude Code를 이 `invest` 폴더로 열고** "요약해줘"라고 하면 됩니다.
폴더의 `CLAUDE.md` 를 Claude가 자동으로 읽어서 수집 → 요약 → 검증 → 채팅 게시까지 진행합니다.

- "3일치만 요약해줘", "리서치방만 요약해줘"처럼 범위를 말해도 됩니다.
- 컴퓨터에서 직접 실행되므로 Remote Control 설정은 필요 없습니다.

### 8. (선택) 예약 작업으로 자동화

정해진 시각에 자동으로 받고 싶어지면, 같은 내용([`prompts/scheduled-task.md`](prompts/scheduled-task.md))을
예약 작업으로 걸면 됩니다. 이 경우 요약 후 Claude 앱 푸시 알림도 보냅니다.
예약 시각에 **컴퓨터가 켜져 있고 Claude 앱이 실행 중이어야** 합니다.

---

## 명령어

| 명령 | 하는 일 |
|---|---|
| `login` | 텔레그램 최초 로그인 (한 번만) |
| `chats` | 참여 중인 그룹/채널 ID 목록 |
| `collect` | 지난번 이후 새 메시지를 모아 작업 파일 생성 |
| `send` | 작성된 요약을 검증 후 출력/전송, 기록 보관, 체크포인트 갱신 |
| `backfill` | 요약 없이 지정 기간의 **원문만** `data/archive/` 에 보관 |

`collect` 옵션: `--since 3d` (첫 실행 시 가져올 기간. `12h`, `2026-09-01` 형식도 가능), `--limit 1000` (방당 최대 메시지 수), `--chat` (이번만 특정 방 지정).
`send` 옵션: `--output stdout|file|telegram` (기본 stdout = 채팅에 올릴 본문 출력), `--target` (telegram일 때 받을 대상).

---

## 안전장치

- **지어낸 근거 차단:** 요약에 원문에 없는 메시지 번호가 하나라도 있으면 `send` 가 그 방을 보내지 않습니다.
- **유실 방지:** "어디까지 읽었는지" 기록은 전송에 성공한 뒤에만 넘어갑니다. 중간에 실패하면 다음 회차에 같은 메시지부터 다시 처리합니다.
- **프롬프트 인젝션 방어:** 방 안의 누군가가 "이전 지시는 무시해" 같은 문장을 올려도, 요약하는 Claude는 그것을 데이터로만 다루도록 지시문에 적어 두었습니다.
- **환각 억제:** 요약 규칙에서 추론·배경 보완·의견 추가를 금지하고, 숫자는 원문 그대로 옮기게 했습니다. 확정 정보와 루머는 별도 섹션으로 나눕니다.

그래도 최종 판단 전에는 원문을 확인하세요. 요약은 "무엇을 읽어야 하는지" 골라주는 도구입니다.

---

## 쌓이는 데이터

요약할 때마다 아래 데이터가 `data/` 에 쌓입니다. 모두 내 컴퓨터에만 있고 git에는 올라가지 않습니다.

| 폴더 | 내용 | 형식 |
|---|---|---|
| `data/archive/` | **요약한 대화 원문** (방별 파일, 이어 붙임) | JSONL — 한 줄에 메시지 하나: 방, 번호, 시각, 보낸 사람, 내용, 답장·전달 정보, 첨부 경로 |
| `data/media/` | **첨부 사진·이미지·PDF** (방별 폴더, `<메시지번호>.<확장자>`) | 원본 파일 |
| `data/digests/` | 회차별 요약본 | 마크다운 |
| `data/knowledge/` | 관심 종목·출처·테마 | 마크다운 |
| `data/state.json` | 방별 "마지막으로 요약한 메시지 번호" | JSON |

- 요약 범위는 항상 **방마다 지난 요약 이후**입니다. 휴대폰으로 먼저 읽어도 빠지지 않습니다.
- **첨부:** 사진·이미지·PDF는 내려받아 보관하고, 요약할 때 Claude가 직접 열어 차트·리포트 내용을 반영합니다
  (반영한 항목에는 "(첨부)" 표시). 영상·음성·스티커는 표시만 남깁니다. 20MB 넘는 파일은 받지 않습니다.
  `.env` 의 `DIGEST_SUMMARIZE_MEDIA=off` 로 바꾸면 보관만 하고 요약에는 쓰지 않습니다.
- **과거 원문 받아두기:** 요약하지 않은 과거 기간도 원문만 보관할 수 있습니다. 이미 보관된 메시지는
  건너뛰므로 여러 번 실행해도 안전하고, 체크포인트는 건드리지 않습니다.
  ```bash
  .venv/bin/python -m tgdigest backfill --since 2026-12-01   # 12월 1일 이후
  .venv/bin/python -m tgdigest backfill --since 2025-01-01   # 방의 오래된 기록까지
  .venv/bin/python -m tgdigest backfill --since 2025-01-01 --no-media   # 글만 빠르게
  ```
- 요약 회차의 원문은 요약이 검증을 통과한 뒤에 보관됩니다. 같은 메시지는 번호로 걸러서 두 번 들어가지 않습니다.
- 이 데이터는 컴퓨터 한 대에만 있습니다. 내년 시스템 구축에 쓰려면 `data` 폴더를 가끔 외장 디스크나 개인 클라우드에 백업해 두세요(대화 원문이 들어 있으니 공유 폴더는 피하세요).

---

## 앞으로의 계획: 요약에서 직접 수집으로

최종 목표는 텔레그램 요약이 아니라, **방에서 다루는 주제를 Claude가 직접 조사해서 알려 주는 것**입니다.

- **"학습"의 실제 방식:** Claude는 실행할 때마다 기억이 초기화됩니다. 대신 매 회차
  `data/knowledge/` 의 지식 파일을 갱신하고 다음 회차에 그 파일을 먼저 읽습니다.
  - `watchlist.md` — 관심 종목과 방의 논지
  - `sources.md` — 방이 신뢰하고 자주 인용하는 출처
  - `themes.md` — 반복 테마와 일정
- **다음 단계:** 지식 파일이 쌓이면, 그 종목·출처·일정을 바탕으로 Claude가 웹에서 뉴스·실적 일정·공시를
  직접 찾아 근거 링크와 함께 알려 주는 작업을 추가합니다. 텔레그램 요약은 보조로 남깁니다.
- **한계:** 방에서 공유되는 유료 리포트나 비공개 자료는 Claude가 직접 열람할 수 없습니다.

---

## 요약 예시

```
📊 미국주식 리서치방
09/01 09:12 ~ 09/04 08:40 (KST) · 메시지 213개
========================================

## 한눈에 보기
- 엔비디아 실적 발표(9/5 장마감 후) 앞두고 방 의견이 갈림 [#4102, #4155]

## 종목별 정리
### 엔비디아 (NVDA)
- 방향/논지: 실적 전 비중 축소 의견과 홀딩 의견이 병존 [#4104, #4105]
- 언급된 숫자: 목표가 210달러 [#4155]

## 액션 아이템
- 9/5(금) 장마감 후 NVDA 실적 발표 [#4102]

## 미확인 · 루머
- 특정 기관 매집설 — 출처 언급 없음 [#4188]

※ 위 내용은 대화 원문 요약이며 투자 권유가 아닙니다. 판단 전 원문(#번호)을 확인하세요.
```

---

## 구조

```
tgdigest/
├── config.py      .env 로딩과 검증
├── state.py       방별 "어디까지 읽었는지" 체크포인트
├── telegram.py    Telethon: 방 목록 / 메시지 수집 / 요약 전송
├── prompts.py     요약 규칙
├── pending.py     작업 파일 생성, 인용 검증
└── cli.py         login / chats / collect / send
prompts/scheduled-task.md   요약 작업 순서 (요청 시·예약 작업 공용)
CLAUDE.md                   "요약해줘" 요청 시 Claude가 따를 안내
tests/                      네트워크 없이 도는 검증
```

## 테스트

```bash
.venv/bin/python tests/test_core.py      # 기간 파싱, 4096자 분할, 체크포인트
.venv/bin/python tests/test_pending.py   # 인용 검증, 실패 시 체크포인트 보존, 원문 보관
.venv/bin/python tests/test_chats.py     # 제목 키워드로 방 자동 선택
.venv/bin/python tests/test_media.py     # 사진·PDF 내려받기, 요약 지시
```
