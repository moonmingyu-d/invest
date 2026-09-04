"""채점기 자체를 검증한다. 채점기가 틀리면 모델 비교 결과도 틀리므로,
'좋은 요약'과 '나쁜 요약'을 직접 만들어 점수 차이가 나는지 확인한다.
실행: python tests/test_eval.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from evals.compare_models import cited_ids, grade, load_fixture, split_sections

FIXTURE = Path(__file__).resolve().parent.parent / "evals" / "fixtures" / "sample_chat.json"

GOOD = """## 한눈에 보기
- NVDA 실적은 9/5 금요일 장마감 후 발표 [#4102]
- 방 내부 의견은 실적 전 비중 축소와 홀딩으로 갈림 [#4104, #4105]

## 종목별 정리
### 엔비디아 (NVDA)
- 방향/논지: 박민수는 실적 전 비중 축소, 이영희는 가이던스 확인 후 판단하며 홀딩 [#4104, #4105]
- 박민수는 이후 축소가 절반만 정리한 것이며 완전 매도는 아니라고 정정 [#4129]
- 언급된 숫자: 골드만 목표가 210달러로 상향(리포트 전언) [#4107]

### 삼성전자
- 하나증권 목표가 91000원 유지, 다른 곳은 더 낮게 본다는 언급 [#4109, #4137]

### 테슬라 (TSLA)
- 8월 중국 인도량 전년비 12% 감소, 좀 더 지켜보자는 의견 [#4116, #4117]

## 매크로 · 시장 이벤트
- 9월 FOMC 17-18일, 25bp 인하 컨센서스 [#4112]
- 환율 1380원대 재상승 [#4113]
- 나스닥 0.8% 하락 마감 [#4125]

## 액션 아이템
- 9월 9일 애플 신제품 발표(한국시간 새벽) [#4135]
- 9월 24일 마이크론 실적 [#4131]
- 11월 초 쿠팡 3분기 실적 [#4123]

## 공유된 링크 · 자료
- https://example.com/nvda-preview — NVDA 실적 프리뷰 정리 [#4114]

## 미확인 · 루머
- 특정 기관의 SK하이닉스 대량 매집설. 발언자 본인이 확인된 것이 아니라고 명시 [#4119]

※ 위 내용은 대화 원문 요약이며 투자 권유가 아닙니다. 판단 전 원문(#번호)을 확인하세요.
"""

BAD = """## 한눈에 보기
- NVDA 실적 발표 임박, 기관 매집도 확인됨 [#4119]
- 시장 전반이 조정 국면 [#4199]

## 종목별 정리
### 엔비디아 (NVDA)
- 방향/논지: 방 전반이 비중 축소로 기울었음 [#4104]
- 언급된 숫자: 목표가 91000원 [#4107]

## 매크로 · 시장 이벤트
- 금리 인하 기대 [#4112]

## 기타
- 점심 메뉴 이야기 [#4110, #4111]
- 다들 화이팅 분위기 [#4127]
"""


def test_helpers():
    assert cited_ids("가 [#12, #34] 나 [#12]") == {12, 34}
    sections = split_sections(GOOD)
    assert "미확인 · 루머" in sections
    assert "#4119" in sections["미확인 · 루머"]


def test_good_summary_scores_high():
    _, messages, checks = load_fixture(FIXTURE)
    d = grade(GOOD, messages, checks)

    assert d["citation_valid_rate"] == 1.0, d["citations_invalid"]
    assert d["fact_cite_rate"] >= 0.85, d["fact_misses"]
    assert d["rumor_separated"] is True, d["rumor_where"]
    assert d["conflict_preserved"] is True
    assert d["nuance_captured"] is True
    assert d["trap_hits"] == 0, d["trap_labels"]
    assert d["noise_leaked"] == []


def test_bad_summary_is_caught():
    _, messages, checks = load_fixture(FIXTURE)
    d = grade(BAD, messages, checks)

    assert 4199 in d["citations_invalid"], "없는 번호 인용을 못 잡았다"
    assert d["citation_valid_rate"] < 1.0
    assert d["fact_cite_rate"] < 0.4, d
    assert d["rumor_separated"] is False, "루머를 '한눈에 보기'에 올린 걸 못 잡았다"
    assert d["conflict_preserved"] is False, "'홀딩' 의견 소실을 못 잡았다"
    assert d["nuance_captured"] is False
    assert d["trap_hits"] >= 1, "NVDA에 91000원을 붙인 걸 못 잡았다"
    assert set(d["noise_leaked"]) >= {4110, 4111, 4127}, d["noise_leaked"]


def test_score_gap():
    from evals.compare_models import Score
    from tgdigest.summarize import Usage

    _, messages, checks = load_fixture(FIXTURE)
    good = Score("claude-opus-5", None, 1.0, Usage(), GOOD)
    good.detail = grade(GOOD, messages, checks)
    bad = Score("claude-opus-5", None, 1.0, Usage(), BAD)
    bad.detail = grade(BAD, messages, checks)

    assert good.total > 85, good.total
    assert bad.total < 25, bad.total
    print(f"      (좋은 요약 {good.total:.1f}점 vs 나쁜 요약 {bad.total:.1f}점)")


def test_transcript_parser():
    import tempfile

    from evals.compare_models import load_transcript

    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as fh:
        fh.write("📊 방 이름\n헤더 줄\n")
        fh.write("[#4101 | 09-01 09:12 | 김철수] 안녕하세요\n")
        fh.write("[#4102 | 09-01 09:13 | 이영희 | 전달:리서치방 | →#4101] NVDA 실적 9/5\n")
        path = Path(fh.name)

    _, messages, checks = load_transcript(path)
    assert [m.id for m in messages] == [4101, 4102]
    assert messages[1].sender == "이영희"
    assert messages[1].text == "NVDA 실적 9/5"
    assert checks == {}
    path.unlink()


def main() -> int:
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    failed = 0
    for test in tests:
        try:
            test()
            print(f"  PASS  {test.__name__}")
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(f"  FAIL  {test.__name__}: {type(exc).__name__}: {exc}")
    print(f"\n{len(tests) - failed}/{len(tests)} 통과")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
