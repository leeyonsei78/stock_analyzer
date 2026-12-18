#!/usr/bin/env python3
"""EW-50(고정 50종목 동일가중) 벤치마크 · 지수 벤치마크 상시 산출 유틸리티 (V3).

배경 (work/stock_paper_q1/data_logic_gap_diagnosis.md C-3)
  - 지수(KOSPI) 알파는 시장 베타를 섞는다. Track B(고정 50종목)의 "선택 알파"는
    **유니버스 50종목 동일가중 평균 수익률(EW-50)** 대비로 봐야 한다.
  - 2026년 12월 파일럿 데이터에서 1시간 선택 알파가 −0.18~−0.30%p (Wilcoxon p ≤ 0.0008)로
    나온 가장 강한 결과가 이 벤치마크에서 나왔다.
  - V3부터는 정시 스냅샷·실험 로그를 저장할 때마다 EW-50 수익률과 지수 수익률을 함께 저장한다.

정의
  - `ew50_return`  : 유니버스 50종목의 **같은 시점 당일 등락률(`change_pct`)의 단순 평균**(%).
                     = 직전 거래일 공식 종가 대비 동일가중 포트폴리오 수익률.
  - `ew50_level`   : 직전 종가를 1000으로 둔 동일가중 의사지수 = 1000 × (1 + ew50_return/100).
                     두 스냅샷의 level 비로 같은 날 구간 수익률을 구한다:
                     ew50_return_between(a, b) = (b.level / a.level − 1) × 100.
  - `kospi_change_pct` / `kosdaq_change_pct` : 같은 시점 지수 등락률(%).
  - 한 종목이라도 빠지면 `ew50_n`·`ew50_missing` 에 남긴다(조용히 채우지 않는다).

사용법
    from ew_benchmark import benchmark_block
    bm = benchmark_block(quotes, indices, universe)
    # {"ew50_return": -0.12, "ew50_level": 998.8, "ew50_n": 50, "ew50_missing": [],
    #  "kospi_level": 5150.48, "kospi_change_pct": -0.06,
    #  "kosdaq_level": 746.92, "kosdaq_change_pct": 0.47}

표준 라이브러리만 사용한다.
"""
from __future__ import annotations

from typing import Iterable, Optional

EW50_LEVEL_BASE = 1000.0


def _num(value) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        cleaned = value.replace(",", "").replace("%", "").strip()
        try:
            return float(cleaned)
        except ValueError:
            return None
    return None


def universe_tickers(universe: Optional[dict]) -> Optional[list[str]]:
    """universe_50.json 형태({"stocks":[{"ticker":...}]}) 또는 ticker 리스트에서 티커 목록."""
    if universe is None:
        return None
    if isinstance(universe, dict):
        stocks = universe.get("stocks")
        if isinstance(stocks, list):
            return [str(s.get("ticker")) for s in stocks if isinstance(s, dict) and s.get("ticker")]
        return None
    if isinstance(universe, (list, tuple, set)):
        return [str(t) for t in universe]
    return None


def quote_change_pct(quote) -> Optional[float]:
    """시세 dict/숫자에서 등락률(%) 추출. 키 별칭을 허용한다."""
    if isinstance(quote, (int, float)) and not isinstance(quote, bool):
        return float(quote)
    if not isinstance(quote, dict):
        return None
    for key in ("change_pct", "day_pct", "chg_pct", "fluctuationsRatio", "day_change_pct"):
        if key in quote:
            val = _num(quote.get(key))
            if val is not None:
                return val
    return None


def compute_ew50(quotes: dict, universe: Optional[dict] = None) -> dict:
    """고정 50종목 동일가중 평균 수익률(당일 등락률 기준).

    quotes: {ticker: {...change_pct...}} (또는 {ticker: float})
    universe: universe_50.json 로드 결과(없으면 quotes의 모든 티커를 유니버스로 간주)
    """
    quotes = quotes or {}
    tickers = universe_tickers(universe)
    if tickers is None:
        tickers = sorted(quotes.keys())
    values: list[float] = []
    missing: list[str] = []
    for t in tickers:
        chg = quote_change_pct(quotes.get(t)) if t in quotes else None
        if chg is None:
            missing.append(t)
        else:
            values.append(chg)
    if not values:
        return {
            "ew50_return": None,
            "ew50_level": None,
            "ew50_n": 0,
            "ew50_universe": len(tickers),
            "ew50_missing": missing,
        }
    mean_pct = sum(values) / len(values)
    return {
        "ew50_return": round(mean_pct, 4),
        "ew50_level": round(EW50_LEVEL_BASE * (1.0 + mean_pct / 100.0), 4),
        "ew50_n": len(values),
        "ew50_universe": len(tickers),
        "ew50_missing": missing,
    }


def ew50_return_between(level_a: Optional[float], level_b: Optional[float]) -> Optional[float]:
    """두 스냅샷의 ew50_level 로 같은 날 구간 수익률(%) 계산."""
    a, b = _num(level_a), _num(level_b)
    if a is None or b is None or a == 0:
        return None
    return round((b / a - 1.0) * 100.0, 4)


def index_summary(indices: Optional[dict]) -> dict:
    """지수 dict에서 KOSPI/KOSDAQ 레벨·등락률을 꺼낸다.

    기존 로그의 지수 표기는 두 가지다:
      · openai_experiment: {"KOSPI": {"level": 5150.48, "change_pct": -0.06}, ...}
      · research_log(폴리): {"KOSPI": {"price": 5150.48, "day_pct": -0.06, ...}, ...}
    """
    out: dict = {
        "kospi_level": None, "kospi_change_pct": None,
        "kosdaq_level": None, "kosdaq_change_pct": None,
    }
    if not isinstance(indices, dict):
        return out
    for key, prefix in (("KOSPI", "kospi"), ("KOSDAQ", "kosdaq")):
        node = indices.get(key)
        if node is None:
            continue
        if isinstance(node, (int, float)):
            out[f"{prefix}_level"] = float(node)
            continue
        if isinstance(node, dict):
            level = None
            for k in ("level", "price", "close", "value"):
                if node.get(k) is not None:
                    level = _num(node.get(k))
                    if level is not None:
                        break
            chg = None
            for k in ("change_pct", "day_pct", "chg_pct", "change"):
                if node.get(k) is not None:
                    chg = _num(node.get(k))
                    if chg is not None:
                        break
            out[f"{prefix}_level"] = level
            out[f"{prefix}_change_pct"] = chg
    return out


def benchmark_block(quotes: dict, indices: Optional[dict] = None,
                    universe: Optional[dict] = None) -> dict:
    """로그·스냅샷에 저장할 벤치마크 블록(EW-50 + 지수)."""
    ew = compute_ew50(quotes, universe)
    idx = index_summary(indices)
    block = {"ew50_return": ew["ew50_return"], "ew50_level": ew["ew50_level"],
             "ew50_n": ew["ew50_n"], "ew50_missing": ew["ew50_missing"]}
    block.update(idx)
    return block


def benchmark_fields(block: dict) -> dict:
    """레코드 최상위에 바로 꺼내 쓰는 핵심 필드(ew50_return·지수 등락률)."""
    return {
        "ew50_return": block.get("ew50_return"),
        "ew50_level": block.get("ew50_level"),
        "kospi_change_pct": block.get("kospi_change_pct"),
        "kosdaq_change_pct": block.get("kosdaq_change_pct"),
    }


def regime_snapshot(quotes: dict, indices: Optional[dict] = None,
                    supply: Optional[dict] = None,
                    picks: Optional[Iterable[dict]] = None) -> dict:
    """원자료 레짐 지표 묶음(사후 다각도 분석용) — 규칙·픽 판정에는 쓰지 않는다.

    V3 원칙(2026-12-19 사용자 지시): 적중률 개선에 쓸 변수(확신도·수급·거래량·시장 폭)를
    규칙을 흔들지 않고 **매 레코드에 원자료 필드로 빠짐없이 기록**해 둔다.
    지수 이평선·VIX·외인 연속 순매도 일수 같은 국면 지표는 기록된 지수 레벨/공개 일봉에서
    사후에 파생할 수 있으므로, 여기서는 그때그때 바로 계산되는 값만 남긴다.
    """
    quotes = quotes or {}
    out: dict = {
        "n_quotes": len(quotes),
        "breadth_up_pct": None,
        "breadth_mean_change_pct": None,
        "volume_sum": None,
        "supply_coverage": None,
        "foreign_net_sum": None,
        "institution_net_sum": None,
        "supply_both_buy_count": None,
        "mean_confidence": None,
        "n_confidence_ge_0_5": None,
        "n_confidence_ge_0_6": None,
    }
    chgs = [c for c in (quote_change_pct(q) for q in quotes.values()) if c is not None]
    if chgs:
        out["breadth_up_pct"] = round(sum(1 for c in chgs if c > 0) / len(chgs) * 100.0, 2)
        out["breadth_mean_change_pct"] = round(sum(chgs) / len(chgs), 4)
    vols = [_num(q.get("volume")) for q in quotes.values() if isinstance(q, dict)]
    vols = [v for v in vols if v is not None]
    if vols:
        out["volume_sum"] = int(sum(vols))

    stocks = None
    if isinstance(supply, dict):
        stocks = supply.get("stocks") if isinstance(supply.get("stocks"), dict) else supply
    if isinstance(stocks, dict) and stocks:
        f_vals = [_num(v.get("foreign")) or 0.0 for v in stocks.values() if isinstance(v, dict)]
        i_vals = [_num(v.get("institution")) or 0.0 for v in stocks.values() if isinstance(v, dict)]
        out["supply_coverage"] = len(stocks)
        out["foreign_net_sum"] = int(sum(f_vals))
        out["institution_net_sum"] = int(sum(i_vals))
        out["supply_both_buy_count"] = sum(
            1 for v in stocks.values()
            if isinstance(v, dict) and (_num(v.get("foreign")) or 0) > 0 and (_num(v.get("institution")) or 0) > 0
        )

    if picks:
        confs = [_num(p.get("confidence")) for p in picks if isinstance(p, dict)]
        confs = [c for c in confs if c is not None]
        if confs:
            out["mean_confidence"] = round(sum(confs) / len(confs), 4)
            out["n_confidence_ge_0_5"] = sum(1 for c in confs if c >= 0.5)
            out["n_confidence_ge_0_6"] = sum(1 for c in confs if c >= 0.6)
    return out


if __name__ == "__main__":  # pragma: no cover - 수동 확인용
    import json
    import sys

    if len(sys.argv) >= 2:
        doc = json.loads(open(sys.argv[1], encoding="utf-8").read())
        print(json.dumps(benchmark_block(doc.get("quotes") or {}, doc.get("indices")), ensure_ascii=False))
    else:
        print(__doc__)
