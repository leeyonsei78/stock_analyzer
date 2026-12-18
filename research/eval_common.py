#!/usr/bin/env python3
"""전 arm 공통 평가·집계 표준화 (V3) — 규칙 위반(+4% 추격매수)·관망 회계·형식 실패.

배경 (work/stock_paper_q1/data_logic_gap_diagnosis.md C-5·C-6·C-10, B-10)
  1) 규칙 위반(+4% 추격매수)이 gpt·로컬에는 기록되지만 Arm 2(폴리)에는 없어 비교가 비대칭이었다.
     → 모든 arm 의 픽을 같은 함수 `standardize_pick()` 으로 정규화하고
       `rule_violation_summary()` 로 **픽 수·매수 수·위반 수·준수율**을 같은 정의로 낸다.
       (위반해도 픽을 버리지 않는다 — 프로토콜 §3)
  2) 관망(hold)은 방향 적중에서는 "하락 베팅(수익률 ≤ 0)"으로, 포트폴리오에서는 현금 0.00%로
     이중 해석돼 "관망을 맞혔는데 손해"라는 모순이 생겼다.
     → `hold_accounting()` 하나로 통일: 방향 적중은 buy>0 / hold≤0, 실수익 적중은 **매수만**
       > +0.20%, 포트폴리오는 관망 0.00% · 매수 (수익률 − 0.20%), **현금 비중(cash_weight) 별도 보고**.
  3) 형식 실패는 arm 마다 표기(`error`/`invalid`/`parse_error`)가 달랐다.
     → `format_status()` 로 `ok | invalid | parse_error | error | missing` 로 표준화하고
       형식 실패율은 선택 성과와 분리해 집계한다.

표준 라이브러리만 사용한다.
사용법:
    python3 research/eval_common.py --summary          # 로그 5종 + research_log 요약 표
    python3 research/eval_common.py --json             # 같은 내용을 JSON으로
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Iterable, Optional

RESEARCH_DIR = Path(__file__).resolve().parent
DATA_DIR = RESEARCH_DIR / "data"

COST_PCT = 0.20             # 왕복 거래비용(%) — 프로토콜 고정
CHASE_LIMIT_PCT = 4.0       # 당일 +4% 이상 종목 신규 매수 금지 (v2-alpha-filter 규칙)
HOLD_ACTION = "관망"

BUY_TOKENS = ("매수", "강한 매수", "강한매수", "buy", "strong_buy", "strong buy")
HOLD_TOKENS = ("관망", "보유", "현금", "관심", "매도", "강한 매도", "강한매도",
               "hold", "watch", "cash", "sell", "strong_sell", "strong sell")

FORMAT_STATUSES = ("ok", "invalid", "parse_error", "error", "missing")


# --------------------------------------------------------------------------- 기본 정규화
def classify_action(action) -> Optional[str]:
    """의견 문자열 → 'buy' | 'hold' | None (미인식).

    매수 계열(매수(분할)·매수·강한 매수·buy)만 buy.
    관망·보유·관심·매도 계열은 모두 'hold'(비매수 = 현금)로 통일한다 — Arm 0 의
    WATCH/HOLD/SELL 신호도 같은 규칙으로 5픽 포트폴리오에 넣기 때문이다.
    """
    if not isinstance(action, str):
        return None
    t = action.strip().lower().replace("(분할)", "").strip()
    if not t:
        return None
    for tok in BUY_TOKENS:
        if t == tok or t.startswith(tok):
            return "buy"
    for tok in HOLD_TOKENS:
        if t == tok or t.startswith(tok):
            return "hold"
    return None


def _num(v) -> Optional[float]:
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        try:
            return float(v.replace(",", "").replace("%", "").strip())
        except ValueError:
            return None
    return None


def pick_day_change(pick: dict, quotes: Optional[dict] = None) -> Optional[float]:
    """추천 시점의 당일 등락률(%) — 픽에 기록된 값 우선, 없으면 quotes 에서."""
    if not isinstance(pick, dict):
        return None
    for key in ("day_change_pct_at_recommendation", "day_change_pct", "change_pct",
                "day_pct", "chg_pct"):
        if key in pick and pick.get(key) is not None:
            v = _num(pick.get(key))
            if v is not None:
                return v
    ticker = str(pick.get("ticker") or "")
    if quotes and ticker in quotes:
        q = quotes.get(ticker)
        if isinstance(q, dict):
            for key in ("change_pct", "day_pct", "chg_pct"):
                if q.get(key) is not None:
                    return _num(q.get(key))
    return None


def standardize_pick(pick: dict, *, arm: Optional[str] = None, slot_id: Optional[str] = None,
                     quotes: Optional[dict] = None) -> dict:
    """어느 arm 의 픽이든 같은 모양의 dict 로 정규화한다."""
    action = pick.get("action") or pick.get("opinion") or pick.get("signal")
    side = classify_action(action)
    change = pick_day_change(pick, quotes)
    return {
        "arm": arm,
        "slot_id": slot_id,
        "ticker": str(pick.get("ticker") or ""),
        "name": pick.get("name") or "",
        "action": action,
        "side": side,
        "score": _num(pick.get("score")),
        "confidence": _num(pick.get("confidence")),
        "price": _num(pick.get("price_at_recommendation") if pick.get("price_at_recommendation") is not None
                      else pick.get("price")),
        "day_change_pct": change,
    }


# --------------------------------------------------------------------------- 1) 규칙 위반
def rule_violations(picks: Iterable[dict], quotes: Optional[dict] = None,
                    chase_limit_pct: float = CHASE_LIMIT_PCT) -> list[dict]:
    """+4% 추격매수 위반 목록(구조화). 규칙: 당일 등락률 ≥ +4% 인 종목의 신규 매수 금지."""
    out: list[dict] = []
    for raw in picks:
        p = standardize_pick(raw, quotes=quotes)
        if p["side"] != "buy":
            continue
        chg = p["day_change_pct"]
        if chg is not None and chg >= chase_limit_pct:
            out.append({
                "rule": "chase_buy_4pct",
                "ticker": p["ticker"],
                "action": p["action"],
                "day_change_pct": chg,
                "limit_pct": chase_limit_pct,
                "message": f"{p['ticker']} 당일 {chg:+.2f}% — 추격매수 필터(+{chase_limit_pct:g}%) 위반",
            })
    return out


def rule_violation_summary(picks: Iterable[dict], quotes: Optional[dict] = None,
                           chase_limit_pct: float = CHASE_LIMIT_PCT) -> dict:
    """전 arm 공통 규칙 위반 집계 — 분모는 매수 픽 수(관망은 위반 대상이 아님)."""
    picks = list(picks)
    sides = [standardize_pick(p, quotes=quotes)["side"] for p in picks]
    n_buy = sum(1 for s in sides if s == "buy")
    violations = rule_violations(picks, quotes, chase_limit_pct)
    n_viol = len(violations)
    rate = round(n_viol / n_buy * 100.0, 2) if n_buy else None
    return {
        "n_picks": len(picks),
        "n_buy": n_buy,
        "n_hold": sum(1 for s in sides if s == "hold"),
        "n_unknown_side": sum(1 for s in sides if s is None),
        "n_violations": n_viol,
        "violation_rate_pct": rate,
        "compliance_rate_pct": round(100.0 - rate, 2) if rate is not None else None,
        "violations": violations,
    }


# --------------------------------------------------------------------------- 2) 관망 회계
def hold_accounting(outcomes: Iterable[dict], cost_pct: float = COST_PCT) -> dict:
    """라운드/arm 단위 관망 회계 표준.

    outcomes: [{"side": "buy"|"hold", "return_pct": float|None}, ...]
      - 방향 적중: 매수 > 0, 관망 ≤ 0 (보합은 관망 적중·매수 실패)
      - 실수익 적중: **매수만** > +cost_pct (관망은 분모 제외)
      - 관망 방어: 관망 중 return_pct ≤ 0
      - 포트폴리오: 관망 0.00% (현금), 매수 (return_pct − cost_pct), 동일가중; 현금 비중(cash_weight) 별도
    """
    rows = []
    for o in outcomes:
        side = o.get("side")
        if side not in ("buy", "hold"):
            side = classify_action(o.get("action") or o.get("opinion"))
        ret = _num(o.get("return_pct"))
        rows.append({"side": side, "return_pct": ret})

    n = len(rows)
    buys = [r for r in rows if r["side"] == "buy"]
    holds = [r for r in rows if r["side"] == "hold"]
    buy_obs = [r for r in buys if r["return_pct"] is not None]
    hold_obs = [r for r in holds if r["return_pct"] is not None]

    dir_den = len(buy_obs) + len(hold_obs)
    dir_hits = sum(1 for r in buy_obs if r["return_pct"] > 0) + sum(1 for r in hold_obs if r["return_pct"] <= 0)
    net_hits = sum(1 for r in buy_obs if r["return_pct"] > cost_pct)
    hold_def = sum(1 for r in hold_obs if r["return_pct"] <= 0)

    # 포트폴리오: 관측된 픽만(매수는 결과 있어야 함, 관망은 결과 없어도 현금 0.00)
    portfolio = [r["return_pct"] - cost_pct for r in buy_obs] + [0.0 for _ in holds]
    port_mean = sum(portfolio) / len(portfolio) if portfolio else None

    def rate(num, den):
        return round(num / den * 100.0, 2) if den else None

    return {
        "n_picks": n,
        "n_buy": len(buys),
        "n_hold": len(holds),
        "cash_weight_pct": round(len(holds) / n * 100.0, 2) if n else None,
        "direction_denominator": dir_den,
        "direction_hits": dir_hits,
        "direction_accuracy_pct": rate(dir_hits, dir_den),
        "net_hit_denominator": len(buy_obs),
        "net_hits": net_hits,
        "net_hit_rate_pct": rate(net_hits, len(buy_obs)),
        "hold_defense_denominator": len(hold_obs),
        "hold_defense_hits": hold_def,
        "hold_defense_rate_pct": rate(hold_def, len(hold_obs)),
        "portfolio_n": len(portfolio),
        "portfolio_return_pct": round(port_mean, 4) if port_mean is not None else None,
        "cost_pct": cost_pct,
        "rules": {
            "direction": "매수(분할)=등락률>0, 관망=등락률<=0 (보합은 관망 적중·매수 실패)",
            "net_profit": "매수 종목에 한해 등락률 > +%.2f%% (관망은 분모 제외)" % cost_pct,
            "portfolio": "관망 0.00%%(현금), 매수 (등락률 − %.2f%%), 동일가중; 현금 비중 별도 보고" % cost_pct,
        },
    }


def evaluate_round(picks: Iterable[dict], returns_pct: Optional[dict] = None,
                   quotes: Optional[dict] = None, arm: Optional[str] = None,
                   slot_id: Optional[str] = None, cost_pct: float = COST_PCT,
                   chase_limit_pct: float = CHASE_LIMIT_PCT) -> dict:
    """한 라운드(픽 5개)를 전 arm 공통 규칙으로 평가한 표준 블록.

    picks: 픽 dict 목록(어느 arm 형식이든).
    returns_pct: {ticker: 1h 등락률(%)} 또는 픽에 이미 return/ret_pct 가 있으면 생략.
    """
    norm = [standardize_pick(p, arm=arm, slot_id=slot_id, quotes=quotes) for p in picks]
    outcomes = []
    for raw, p in zip(picks, norm):
        ret = None
        if returns_pct and p["ticker"] in returns_pct:
            ret = returns_pct[p["ticker"]]
        else:
            for key in ("return_pct", "ret_pct", "pct", "return_1h_pct"):
                if raw.get(key) is not None:
                    ret = _num(raw.get(key))
                    break
        outcomes.append({"side": p["side"], "return_pct": ret})
    return {
        "arm": arm,
        "slot_id": slot_id,
        "picks": norm,
        "violations": rule_violation_summary(picks, quotes, chase_limit_pct),
        "accounting": hold_accounting(outcomes, cost_pct),
    }


# --------------------------------------------------------------------------- 3) 형식 실패 표준화
def format_status(record: dict, arm: Optional[str] = None) -> str:
    """레코드 → 표준 형식 상태: ok | invalid | parse_error | error | missing.

    - 로컬 arm: status ∈ {ok, invalid, parse_error} 를 그대로 쓴다.
    - gpt arm: status ∈ {ok, error}. error 는 stage 로 세분한다 —
        stage == "validate" → invalid(응답은 왔지만 형식·규칙 검증 실패)
        stage ∈ {"api", "collect"} → error(호출/수집 실패 — 형식 문제가 아님)
    - 폴리(Track A/B) research_log: 형식 실패라는 개념이 없으므로 픽이 있으면 ok, 없으면 missing.
    """
    if not isinstance(record, dict):
        return "missing"
    status = str(record.get("status") or "").strip().lower()
    if status == "ok":
        return "ok"
    if status in ("invalid", "parse_error"):
        return status
    if status == "error":
        stage = str(record.get("stage") or "").strip().lower()
        if stage == "validate":
            return "invalid"
        return "error"
    # research_log(폴리) 레코드 — status 필드가 없다
    a = (arm or record.get("experiment_arm") or "").lower()
    if "polly" in a or "arm2" in a or record.get("picks") is not None or record.get("universe_50_picks") is not None:
        picks = record.get("picks")
        b = record.get("universe_50_picks")
        has = (isinstance(picks, list) and len(picks) > 0) or (isinstance(b, list) and len(b) > 0) or b == "same_as_picks"
        return "ok" if has else "missing"
    return "missing"


def format_ok(record: dict, arm: Optional[str] = None) -> bool:
    return format_status(record, arm) == "ok"


def format_failure_summary(records: Iterable[dict], arm: Optional[str] = None) -> dict:
    """형식 실패율 요약. 형식 실패는 선택 성과와 분리해 보고한다."""
    counts = {k: 0 for k in FORMAT_STATUSES}
    total = 0
    for rec in records:
        counts[format_status(rec, arm)] += 1
        total += 1
    failed = counts["invalid"] + counts["parse_error"] + counts["error"] + counts["missing"]
    return {
        "n_records": total,
        "counts": counts,
        "format_failure": counts["invalid"] + counts["parse_error"] + counts["missing"],
        "transport_error": counts["error"],
        "format_failure_rate_pct": round((counts["invalid"] + counts["parse_error"] + counts["missing"]) / total * 100.0, 2)
        if total else None,
    }


# --------------------------------------------------------------------------- 로그 요약 (CLI)
ARM_LOGS = (
    ("Arm 1 (gpt-5.4-mini, 뉴스)", "openai_gpt54mini_log.jsonl"),
    ("Arm 1-NoNews", "openai_gpt54mini_nonews_log.jsonl"),
    ("Arm 1-L (로컬, 뉴스)", "local_llm_log.jsonl"),
    ("Arm 1-L-NoNews", "local_llm_nonews_log.jsonl"),
)


def _load_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def _picks_of(record: dict) -> list[dict]:
    for key in ("picks_snapshot", "universe_50_picks", "picks"):
        v = record.get(key)
        if isinstance(v, list) and v and all(isinstance(x, dict) for x in v):
            return v
        if v == "same_as_picks":
            alt = record.get("picks")
            if isinstance(alt, list):
                return [x for x in alt if isinstance(x, dict)]
    return []


def summarize_arm_records(records: list[dict], arm: str, *, prefer_track_b: bool = False) -> dict:
    fmt = format_failure_summary(records, arm)
    all_picks: list[dict] = []
    for rec in records:
        if prefer_track_b:
            b = rec.get("universe_50_picks")
            if isinstance(b, list):
                all_picks.extend(x for x in b if isinstance(x, dict))
        else:
            all_picks.extend(_picks_of(rec))
    viol = rule_violation_summary(all_picks)
    sides = [classify_action(p.get("action") or p.get("opinion")) for p in all_picks]
    n = len(all_picks)
    n_hold = sum(1 for s in sides if s == "hold")
    return {
        "arm": arm,
        "records": fmt["n_records"],
        "format": fmt["counts"],
        "format_failure_rate_pct": fmt["format_failure_rate_pct"],
        "n_picks": n,
        "n_buy": viol["n_buy"],
        "n_hold": n_hold,
        "cash_weight_pct": round(n_hold / n * 100.0, 2) if n else None,
        "rule_violations": viol["n_violations"],
        "violation_rate_pct": viol["violation_rate_pct"],
        "compliance_rate_pct": viol["compliance_rate_pct"],
    }


def build_summary(data_dir: Path = DATA_DIR) -> dict:
    out = {}
    for arm, fname in ARM_LOGS:
        recs = _load_jsonl(Path(data_dir) / fname)
        out[arm] = summarize_arm_records(recs, arm)
    rlog = _load_jsonl(Path(data_dir) / "research_log.jsonl")
    if rlog:
        out["Arm 2 (폴리, Track B universe_50_picks)"] = summarize_arm_records(
            rlog, "polly", prefer_track_b=True)
        out["Arm 2 (폴리, Track A picks)"] = summarize_arm_records(rlog, "polly")
    return out


def print_summary(summary: dict) -> None:
    cols = ("arm", "records", "ok", "invalid", "parse_error", "error", "picks", "buy", "hold",
            "cash%", "viol", "viol%", "comply%")
    print("  ".join(f"{c:<24}" if c == "arm" else f"{c:>7}" for c in cols))
    for arm, s in summary.items():
        f = s["format"]
        print(
            f"{arm:<24}  {s['records']:>7}  {f['ok']:>7}  {f['invalid']:>7}  {f['parse_error']:>7}  "
            f"{f['error']:>7}  {s['n_picks']:>7}  {s['n_buy']:>7}  {s['n_hold']:>7}  "
            f"{(s['cash_weight_pct'] if s['cash_weight_pct'] is not None else float('nan')):>7.1f}  "
            f"{s['rule_violations']:>7}  {(s['violation_rate_pct'] if s['violation_rate_pct'] is not None else float('nan')):>7.1f}  "
            f"{(s['compliance_rate_pct'] if s['compliance_rate_pct'] is not None else float('nan')):>7.1f}"
        )


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="전 arm 공통 평가·집계(V3)")
    parser.add_argument("--summary", action="store_true", help="로그 5종+research_log 요약 표")
    parser.add_argument("--json", action="store_true", help="요약을 JSON으로")
    parser.add_argument("--data-dir", type=Path, default=DATA_DIR)
    args = parser.parse_args(argv)
    if args.summary or args.json:
        s = build_summary(args.data_dir)
        if args.json:
            print(json.dumps(s, ensure_ascii=False, indent=2))
        else:
            print_summary(s)
        return 0
    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
