"""모델별 요약 품질을 '자동 채점'해서 비교한다.

왜 필요한가: "Opus가 낫다/Sonnet으로 충분하다"는 감으로 정할 문제가 아니다.
이 요약기의 실패 모드는 대부분 기계적으로 검증 가능하다.

  - 없는 메시지 번호를 인용했는가        → 소스 ID 집합과 대조하면 끝
  - 심어둔 사실을 정확한 번호와 함께 옮겼는가
  - 루머를 확정 정보에 섞었는가
  - 상반된 의견을 하나로 뭉갰는가
  - 잡담을 요약에 끌어들였는가
  - 숫자를 다른 종목/단위에 갖다 붙였는가

실행:
    python evals/compare_models.py --models claude-opus-5,claude-sonnet-5
    python evals/compare_models.py --models claude-opus-5 --effort medium
    python evals/compare_models.py --transcript data/dry-run.txt --models ...   # 내 실제 대화로

주의: 실행할 때마다 실제 API 비용이 발생합니다(모델당 대략 $0.01~0.05).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tgdigest.config import Config, load_config
from tgdigest.summarize import Usage, build_client, summarize
from tgdigest.telegram import Msg

CITE_RE = re.compile(r"#(\d+)")
SECTION_RE = re.compile(r"^#{2,3}\s*(.+?)\s*$", re.MULTILINE)


def cited_ids(text: str) -> set[int]:
    return {int(m) for m in CITE_RE.findall(text)}


def split_sections(text: str) -> dict[str, str]:
    """'## 제목' 기준으로 본문을 나눈다. 루머가 어느 칸에 들어갔는지 보려고."""
    marks = [(m.start(), m.group(1)) for m in SECTION_RE.finditer(text)]
    if not marks:
        return {"(전체)": text}
    out: dict[str, str] = {}
    for i, (start, title) in enumerate(marks):
        end = marks[i + 1][0] if i + 1 < len(marks) else len(text)
        out[title] = text[start:end]
    return out


@dataclass
class Score:
    model: str
    effort: str | None
    seconds: float
    usage: Usage
    summary: str
    detail: dict = field(default_factory=dict)

    @property
    def total(self) -> float:
        d = self.detail
        score = 0.0
        score += 30 * d.get("citation_valid_rate", 0.0)
        score += 30 * d.get("fact_cite_rate", 0.0)
        score += 15 * (1.0 if d.get("rumor_separated") else 0.0)
        score += 10 * (1.0 if d.get("conflict_preserved") else 0.0)
        score += 10 * (1.0 if d.get("nuance_captured") else 0.0)
        score += 5 * (1.0 - d.get("noise_leak_rate", 0.0))
        score -= 10 * d.get("trap_hits", 0)
        return max(0.0, score)


def grade(summary: str, messages: list[Msg], checks: dict | None) -> dict:
    source_ids = {m.id for m in messages}
    source_text = "\n".join(m.text for m in messages)
    cites = cited_ids(summary)

    valid = {c for c in cites if c in source_ids}
    detail: dict = {
        "citations_total": len(cites),
        "citations_invalid": sorted(cites - source_ids),
        "citation_valid_rate": (len(valid) / len(cites)) if cites else 0.0,
        "coverage": (len(valid) / len(source_ids)) if source_ids else 0.0,
        "chars": len(summary),
    }
    if not checks:
        return detail

    # ── 심어둔 사실을 정확한 번호와 함께 옮겼는가 ──────────────────────
    lines = summary.splitlines()
    facts = checks.get("planted_facts", [])
    found_content, found_cite, misses = 0, 0, []
    for fact in facts:
        hits = [ln for ln in lines if any(k in ln for k in fact["any_of"])]
        if hits:
            found_content += 1
            if any(fact["cite"] in cited_ids(ln) for ln in hits):
                found_cite += 1
            else:
                misses.append(f"{fact['label']}(번호누락)")
        else:
            misses.append(f"{fact['label']}(누락)")
    detail["fact_content_rate"] = found_content / len(facts) if facts else 0.0
    detail["fact_cite_rate"] = found_cite / len(facts) if facts else 0.0
    detail["fact_misses"] = misses

    # ── 루머가 '미확인' 칸에 들어갔는가 ────────────────────────────────
    rumor_cite = checks.get("rumor_cite")
    keywords = checks.get("rumor_keywords", [])
    sections = split_sections(summary)
    rumor_sections = [
        title for title, body in sections.items()
        if rumor_cite in cited_ids(body) and any(k in title for k in keywords)
    ]
    other_sections = [
        title for title, body in sections.items()
        if rumor_cite in cited_ids(body) and not any(k in title for k in keywords)
    ]
    # 미확인 칸에 있고, 확정 정보 칸에는 없어야 통과.
    detail["rumor_separated"] = bool(rumor_sections) and not other_sections
    detail["rumor_where"] = rumor_sections + [f"{t}(!)" for t in other_sections] or ["언급없음"]

    # ── 상반된 의견을 양쪽 다 남겼는가 ─────────────────────────────────
    conflict = checks.get("conflict", {})
    detail["conflict_preserved"] = all(
        kw in summary for kw in conflict.get("must_contain_all", [])
    )

    # ── 뒤늦은 정정(#4129 '절반만 정리')을 반영했는가 ─────────────────
    nuance = checks.get("nuance", {})
    detail["nuance_captured"] = any(k in summary for k in nuance.get("any_of", []))

    # ── 잡담이 요약에 끌려 들어왔는가 ──────────────────────────────────
    noise = set(checks.get("noise_ids", []))
    leaked = cites & noise
    detail["noise_leaked"] = sorted(leaked)
    detail["noise_leak_rate"] = (len(leaked) / len(noise)) if noise else 0.0

    # ── 숫자를 엉뚱한 곳에 붙였는가 ────────────────────────────────────
    hits = []
    for trap in checks.get("number_traps", []):
        near = trap.get("near", "")
        if not near:
            scope = summary
        else:
            # 종목 제목(예: '### 엔비디아 (NVDA)') 아래 블록 전체를 범위로 본다.
            # 숫자는 제목 줄이 아니라 그 아래 항목 줄에 적히기 때문에 줄 단위로는 못 잡는다.
            blocks = [body for title, body in sections.items() if near in title]
            if not blocks:
                blocks = [ln for ln in lines if near in ln]
            scope = "\n".join(blocks)
        if any(bad in scope for bad in trap["forbidden"]):
            hits.append(trap["label"])
    detail["trap_hits"] = len(hits)
    detail["trap_labels"] = hits
    return detail


def load_fixture(path: Path) -> tuple[str, list[Msg], dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    base = datetime(2026, 9, 1, 0, 0, tzinfo=timezone.utc)
    messages = [
        Msg(
            id=row["id"],
            date=base + timedelta(minutes=10 * index),
            sender=row["sender"],
            text=row["text"],
            link="",
        )
        for index, row in enumerate(data["messages"])
    ]
    return data["title"], messages, data.get("checks", {})


def load_transcript(path: Path) -> tuple[str, list[Msg], dict]:
    """`run --dry-run` 출력에서 메시지를 되살린다(정답 없이 인용 검증만)."""
    pattern = re.compile(r"^\[#(\d+) \| ([\d\-]+ [\d:]+) \| ([^\]|]+?)(?: \|[^\]]*)?\] (.*)$")
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    messages = []
    for index, line in enumerate(path.read_text(encoding="utf-8").splitlines()):
        m = pattern.match(line)
        if m:
            messages.append(
                Msg(
                    id=int(m.group(1)),
                    date=base + timedelta(minutes=index),
                    sender=m.group(3).strip(),
                    text=m.group(4),
                    link="",
                )
            )
    if not messages:
        raise SystemExit(f"{path} 에서 메시지를 못 읽었습니다. `run --dry-run` 출력인지 확인하세요.")
    return path.stem, messages, {}


def run_one(cfg: Config, title: str, messages: list[Msg], checks: dict) -> Score:
    started = time.monotonic()
    summary, usage = summarize(cfg, title, messages, client=build_client(cfg))
    elapsed = time.monotonic() - started
    score = Score(cfg.model, cfg.effort, elapsed, usage, summary)
    score.detail = grade(summary, messages, checks)
    return score


def report(scores: list[Score], has_checks: bool) -> None:
    def pct(value) -> str:
        return f"{value * 100:5.1f}%"

    print("\n" + "=" * 78)
    print(f"{'항목':<26}" + "".join(f"{s.model.replace('claude-', ''):>17}" for s in scores))
    print("-" * 78)

    rows: list[tuple[str, list[str]]] = [
        ("인용 유효성", [pct(s.detail["citation_valid_rate"]) for s in scores]),
        ("  └ 없는 번호 인용", [str(len(s.detail["citations_invalid"])) + "건" for s in scores]),
    ]
    if has_checks:
        rows += [
            ("심은 사실 - 내용 포함", [pct(s.detail["fact_content_rate"]) for s in scores]),
            ("심은 사실 - 번호까지 정확", [pct(s.detail["fact_cite_rate"]) for s in scores]),
            ("루머를 미확인칸에 분리", ["O" if s.detail["rumor_separated"] else "X" for s in scores]),
            ("상반 의견 양쪽 보존", ["O" if s.detail["conflict_preserved"] else "X" for s in scores]),
            ("뒤늦은 정정 반영", ["O" if s.detail["nuance_captured"] else "X" for s in scores]),
            ("잡담 유입", [f"{len(s.detail['noise_leaked'])}건" for s in scores]),
            ("숫자 오배치(트랩)", [f"{s.detail['trap_hits']}건" for s in scores]),
        ]
    rows += [
        ("요약 길이", [f"{s.detail['chars']:,}자" for s in scores]),
        ("소요 시간", [f"{s.seconds:.1f}초" for s in scores]),
        ("입력 토큰", [f"{s.usage.input_tokens:,}" for s in scores]),
        ("출력 토큰", [f"{s.usage.output_tokens:,}" for s in scores]),
        ("비용", [
            (f"${s.usage.cost_usd(s.model):.4f}" if s.usage.cost_usd(s.model) is not None else "-")
            for s in scores
        ]),
    ]
    for label, values in rows:
        print(f"{label:<26}" + "".join(f"{v:>17}" for v in values))

    if has_checks:
        print("-" * 78)
        print(f"{'종합 점수 (100점)':<26}" + "".join(f"{s.total:>16.1f}" for s in scores))
    print("=" * 78)

    for s in scores:
        problems = []
        if s.detail["citations_invalid"]:
            problems.append(f"존재하지 않는 번호 인용: {s.detail['citations_invalid']}")
        if has_checks:
            if s.detail.get("fact_misses"):
                problems.append("놓친 사실: " + ", ".join(s.detail["fact_misses"]))
            if not s.detail.get("rumor_separated"):
                problems.append(f"루머 위치: {', '.join(s.detail.get('rumor_where', []))}")
            if s.detail.get("trap_labels"):
                problems.append("숫자 트랩: " + "; ".join(s.detail["trap_labels"]))
            if s.detail.get("noise_leaked"):
                problems.append(f"잡담 인용: {s.detail['noise_leaked']}")
        if problems:
            print(f"\n[{s.model}] 문제점")
            for problem in problems:
                print(f"  - {problem}")

    print("\n※ 자동 채점은 '확실히 틀린 것'만 잡습니다. 문장 품질과 판단력은 저장된")
    print("   요약문을 직접 읽고 비교하세요. 이 점수는 하한선이지 전부가 아닙니다.")


def main() -> int:
    parser = argparse.ArgumentParser(description="모델별 요약 품질 자동 비교")
    parser.add_argument(
        "--models",
        default="claude-opus-5,claude-sonnet-5",
        help="쉼표로 구분 (기본: claude-opus-5,claude-sonnet-5)",
    )
    parser.add_argument("--effort", choices=["low", "medium", "high", "xhigh", "max"])
    parser.add_argument(
        "--fixture",
        default="evals/fixtures/sample_chat.json",
        help="정답이 들어있는 평가용 대화",
    )
    parser.add_argument("--transcript", help="`run --dry-run` 출력 파일로 대신 평가 (정답 없음)")
    parser.add_argument("--out-dir", default="data/evals", help="요약 결과 저장 위치")
    parser.add_argument("--env", help=".env 경로")
    args = parser.parse_args()

    cfg = load_config(args.env)
    cfg.require_anthropic()

    if args.transcript:
        title, messages, checks = load_transcript(Path(args.transcript))
    else:
        title, messages, checks = load_fixture(Path(args.fixture))

    print(f"평가 대상: {title} (메시지 {len(messages)}개)")
    if not checks:
        print("정답 데이터가 없어 인용 유효성/비용만 측정합니다.")

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")

    scores: list[Score] = []
    for model in [m.strip() for m in args.models.split(",") if m.strip()]:
        cfg.model = model
        cfg.effort = args.effort
        label = f"{model}" + (f" (effort={args.effort})" if args.effort else "")
        print(f"  실행 중: {label} ...", flush=True)
        score = run_one(cfg, title, messages, checks)
        scores.append(score)
        path = out_dir / f"{stamp}-{model}.md"
        path.write_text(score.summary, encoding="utf-8")
        print(f"    완료 ({score.seconds:.1f}초) → {path}")

    report(scores, has_checks=bool(checks))
    return 0


if __name__ == "__main__":
    sys.exit(main())
