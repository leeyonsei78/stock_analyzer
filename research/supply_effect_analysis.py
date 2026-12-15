#!/usr/bin/env python3
"""V1 → V2 장중 가집계 수급 도입 전후 비교 (preliminary, read-only).

2026-12-14부터 도입한 장중 외국인·기관 추정가집계(KIS HHPTJ04160200, V2)의
전후 차이를 사전 정의된 두 창에서 기술통계로 비교한다.

  V1 기준선 : 2026-12-07 ~ 2026-12-11 (5거래일, 가집계 없음)
  V2 처치 후 : 2026-12-14 ~ (KR 거래일, 가집계 포함)

정의(프로토콜 §12):
  · 분석 단위 = KR 정규장 라운드(권고 09:00~15:00, 하루 7라운드)의 1시간 뒤 검증.
  · 수급 유효(elegible) 부분집합 = 10:00~15:00 라운드(하루 6라운드).
    09:00 라운드는 가집계 첫 입력(09:30 ±10분) 이전이라 supply_coverage=0이며
    모든 arm에서 동일하므로 수급 효과 비교에서 제외한다.
  · 방향 적중: 매수(분할)은 수익률 > 0, 관망은 <= 0.
  · 데이터 출처:
      - 폴리 Track A/B: research_log.jsonl의 기록 검증 블록
      - gpt-5.4-mini(뉴스포함/제외): 로그의 picks_snapshot과 다음 정시 quotes
      - 로컬 LLM(Arm 1-L): local_llm_log의 ok 레코드(같은 방식, source_timestamp 기준)

사용:
  python3 research/supply_effect_analysis.py
  python3 research/supply_effect_analysis.py --markdown   # 저장용 마크다운 출력
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")

V1_START, V1_END = "2026-12-07", "2026-12-11"
V2_START = "2026-12-14"

REGULAR_HOURS = tuple(range(9, 16))      # 09:00~15:00
ELIGIBLE_HOURS = tuple(range(10, 16))    # 10:00~15:00 (가집계 존재 시간대)


def load_jsonl(name: str):
    path = os.path.join(DATA, name)
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


# ──────────────────────────────────────────────────────────────
# 공통: 값 파싱
# ──────────────────────────────────────────────────────────────

def _frac(v):
    """'3/5', '3/5 (60.0%)', 3 → 3. None if unparsable."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return int(v)
    m = re.match(r"\s*(\d+)", str(v))
    return int(m.group(1)) if m else None


def _total_from(v):
    m = re.search(r"/\s*(\d+)", str(v))
    return int(m.group(1)) if m else None


def block_counts(obj):
    """검증 블록(dict) → (direction_hits, total, net_hits|None).

    여러 시기의 로그 스키마를 모두 받는다:
      - direction_hits / hit_direction / direction_hit / dir_hits (정수 또는 '3/5')
      - details / items / per_pick 배열의 hit·direction_hit 불리언
    """
    if not isinstance(obj, dict):
        return None
    for k in ("direction_hits", "direction_hit", "hit_direction", "dir_hits", "direction_defense_hit"):
        if obj.get(k) is not None:
            h = _frac(obj[k])
            if h is None:
                continue
            tot = obj.get("total") or _total_from(obj[k])
            if not tot:
                continue
            net = None
            for nk in ("net_hits", "net_profit_hits", "real_profit_hits", "real_hit",
                       "hit_net_profit", "real_profit_hit", "hit_real", "net_hit",
                       "real_hits", "net_hits_over_0_2pct", "real_return_defense_hit"):
                if obj.get(nk) is not None:
                    net = _frac(obj[nk])
                    break
            return (h, int(tot), net)
    det = obj.get("details") or obj.get("items") or obj.get("per_pick")
    if isinstance(det, list) and det:
        h = n = net = 0
        has_net = False
        for it in det:
            if not isinstance(it, dict):
                continue
            hv = it.get("hit", it.get("direction_hit", it.get("dir_hit")))
            if hv is None:
                continue
            h += int(bool(hv))
            n += 1
            nv = it.get("net_hit", it.get("real_profit_hit", it.get("real_hit")))
            if nv is not None:
                net += int(bool(nv))
                has_net = True
        if n:
            return (h, n, net if has_net else None)
    return None


# ──────────────────────────────────────────────────────────────
# 폴리 Track A/B: research_log.jsonl의 기록 검증 블록
# ──────────────────────────────────────────────────────────────

def _polly_day(recs, day: str):
    """그 날짜 KR 레코드에서 (hour → track → [hits, total, net]) 추출."""
    out = {}

    def add(hr, tr, c):
        if not c or hr is None:
            return
        e = out.setdefault(hr, {}).setdefault(tr, [0, 0, 0])
        e[0] += c[0]
        e[1] += c[1]
        e[2] += c[2] or 0

    for r in recs:
        ts = r.get("timestamp_kst", "")
        if ts[:10] != day or "US" in r.get("market", ""):
            continue
        hh = int(ts[11:13])

        # 12/10 형식: 권고 레코드에 eval_1h(트랙A)·universe_50_eval_1h(트랙B)
        if isinstance(r.get("eval_1h"), dict):
            add(str(hh).zfill(2), "A", block_counts(r["eval_1h"]))
        if isinstance(r.get("universe_50_eval_1h"), dict):
            add(str(hh).zfill(2), "B", block_counts(r["universe_50_eval_1h"]))

        # validation_1h (공통)
        v = r.get("validation_1h")
        if isinstance(v, dict):
            tgt = (v.get("target_timestamp_kst") or f"{day}T{hh - 1:02d}:00")[11:13]
            c = block_counts(v.get("track_a_b_common") or v)
            add(tgt, "A", c)
            add(tgt, "B", c)

        # verification_1h (여러 스키마)
        v = r.get("verification_1h")
        if isinstance(v, dict):
            t = v.get("target_timestamp_kst") or v.get("target_timestamp") or v.get("ref_timestamp_kst")
            if isinstance(t, str) and len(t) >= 13:
                tgt = t[11:13]
            elif v.get("verified_at_kst"):
                tgt = str(int(str(v["verified_at_kst"])[11:13]) - 1).zfill(2)
            else:
                tgt = str(hh - 1).zfill(2)
            if "track_a_and_b_common" in v:
                c = block_counts(v["track_a_and_b_common"])
                add(tgt, "A", c)
                add(tgt, "B", c)
            elif "track_a" in v or "track_b" in v:
                if "track_a" in v:
                    add(tgt, "A", block_counts(v["track_a"]))
                if "track_b" in v:
                    add(tgt, "B", block_counts(v["track_b"]))
            else:
                c = block_counts(v)
                add(tgt, "A", c)
                add(tgt, "B", c)

        # verification_1h_track_a / _track_b (+ verification_1h_from)
        if "verification_1h_track_a" in r or "verification_1h_track_b" in r:
            frm = r.get("verification_1h_from") or ""
            tgt = frm[11:13] if len(frm) > 12 else str(hh - 1).zfill(2)
            if "verification_1h_track_a" in r:
                add(tgt, "A", block_counts(r["verification_1h_track_a"]))
            if "verification_1h_track_b" in r:
                add(tgt, "B", block_counts(r["verification_1h_track_b"]))

        # V2 형식: verifications { '<ts>_track_a': {...}, 'kr_0900_1h': {track_a,track_b} }
        if isinstance(r.get("verifications"), dict):
            for kk, vv in r["verifications"].items():
                if kk.endswith("_track_a") or kk.endswith("_track_b"):
                    add(kk[11:13], "A" if kk.endswith("_a") else "B", block_counts(vv))
                elif kk.startswith("kr_") and kk.endswith("_1h") and isinstance(vv, dict):
                    hr = kk[3:5]
                    if "track_a" in vv:
                        add(hr, "A", block_counts(vv["track_a"]))
                    if "track_b" in vv:
                        add(hr, "B", block_counts(vv["track_b"]))

        # verification_1h_from_1400 / _1500
        for k in list(r.keys()):
            if k.startswith("verification_1h_from_"):
                vv = r[k]
                if not isinstance(vv, dict):
                    continue
                tgt = k.rsplit("_", 1)[-1][:2]
                if "track_a" in vv:
                    add(tgt, "A", block_counts(vv["track_a"]))
                if "track_b" in vv:
                    add(tgt, "B", block_counts(vv["track_b"]))
    return out


def polly_daily(recs):
    days = sorted({r["timestamp_kst"][:10] for r in recs
                   if "US" not in r.get("market", "") and r["timestamp_kst"][:10] >= V1_START})
    return {d: _polly_day(recs, d) for d in days}


# ──────────────────────────────────────────────────────────────
# gpt-5.4-mini / 로컬 LLM: quotes 그리드 + picks_snapshot
# ──────────────────────────────────────────────────────────────

def _next_hour_key(ts: str) -> str:
    """'2026-12-15T10:01:22+09:00' → '2026-12-15T11'."""
    d = dt.datetime.fromisoformat(ts) + dt.timedelta(hours=1)
    return d.strftime("%Y-%m-%dT%H")


def _build_grid(log_files):
    """{ 'YYYY-MM-DDTHH': {ticker: price} } — 두 gpt 로그의 quotes로 만든다."""
    grid = defaultdict(dict)
    for fn in log_files:
        for r in load_jsonl(fn):
            key = r.get("timestamp_kst", "")[:13]
            for t, v in (r.get("quotes") or {}).items():
                p = v.get("price") if isinstance(v, dict) else v
                if p:
                    grid[key].setdefault(str(t), float(p))
    return grid


def _kr_close_prices():
    """KR 마감 스냅샷 종가 (15:00 라운드의 16:00 목표가 보완용)."""
    out = defaultdict(dict)
    snapdir = os.path.join(DATA, "snapshots")
    for root, _, files in os.walk(snapdir):
        for f in files:
            if not (f.endswith(".json") and ("KR_CLOSE" in f or f.startswith("kr_"))):
                continue
            try:
                d = json.load(open(os.path.join(root, f), encoding="utf-8"))
            except Exception:
                continue
            ts = d.get("captured_at_kst") or d.get("timestamp_kst") or ""
            day = ts[:10] or f[3:11]
            day = f"{day[:4]}-{day[4:6]}-{day[6:8]}" if "-" not in day[:10] else day[:10]
            q = d.get("quotes") or d.get("stocks") or {}
            for t, v in q.items():
                p = (v.get("price") or v.get("closePrice") or v.get("close")) if isinstance(v, dict) else v
                if p:
                    out[day].setdefault(str(t), float(p))
    return out


def _target_price(grid, closes, hk: str, ticker: str):
    if ticker in grid.get(hk, {}):
        return grid[hk][ticker]
    if int(hk[11:13]) >= 16 and ticker in closes.get(hk[:10], {}):
        return closes[hk[:10]][ticker]
    return None


def _clean_ticker(t) -> str:
    t = str(t or "").strip().upper()
    for suf in (".KS", ".KQ", ".KOSPI", ".KOSDAQ"):
        if t.endswith(suf):
            t = t[: -len(suf)]
    return t.zfill(6) if t.isdigit() else t


def _arm_daily_from_log(fname: str, grid, closes):
    """gpt 로그 → {day: {hour: [hits,total,net]}} (뉴스/노뉴스 각 로그)."""
    out = defaultdict(lambda: defaultdict(lambda: [0, 0, 0]))
    for d in load_jsonl(fname):
        ts = d.get("timestamp_kst", "")
        if ts[:10] < V1_START:
            continue
        hh = int(ts[11:13])
        if hh not in REGULAR_HOURS:
            continue
        hk = _next_hour_key(ts)
        for p in (d.get("picks_snapshot") or []):
            t = _clean_ticker(p.get("ticker"))
            if not (len(t) == 6 and t.isdigit()):
                continue
            tp = _target_price(grid, closes, hk, t)
            if tp is None:
                continue
            price = p.get("price_at_recommendation") or p.get("price")
            if not price:
                continue
            ret = (tp / float(price) - 1) * 100
            action = str(p.get("action") or "")
            if action.startswith("매수"):
                hit = ret > 0
                net = ret > 0.2
            else:
                hit = ret <= 0
                net = ret <= 0
            e = out[ts[:10]][str(hh).zfill(2)]
            e[0] += int(hit)
            e[1] += 1
            e[2] += int(net)
    return out


def _local_daily(fname: str, grid, closes):
    """로컬 LLM(Arm 1-L): source_timestamp 기준, status=='ok'만."""
    latest = {}
    for d in load_jsonl(fname):
        if d.get("status") != "ok":
            continue
        src = d.get("source_timestamp_kst") or ""
        if not src or src[:10] < V1_START:
            continue
        if src not in latest or d.get("timestamp_kst", "") > latest[src].get("timestamp_kst", ""):
            latest[src] = d
    out = defaultdict(lambda: defaultdict(lambda: [0, 0, 0]))
    for src, d in latest.items():
        hh = int(src[11:13])
        if hh not in REGULAR_HOURS:
            continue
        hk = _next_hour_key(src)
        for p in (d.get("picks_snapshot") or []):
            t = _clean_ticker(p.get("ticker"))
            if not (len(t) == 6 and t.isdigit()):
                continue
            tp = _target_price(grid, closes, hk, t)
            if tp is None:
                continue
            price = p.get("price_at_recommendation") or p.get("price")
            if not price:
                continue
            ret = (tp / float(price) - 1) * 100
            action = str(p.get("action") or "")
            if action.startswith("매수"):
                hit = ret > 0
                net = ret > 0.2
            else:
                hit = ret <= 0
                net = ret <= 0
            e = out[src[:10]][str(hh).zfill(2)]
            e[0] += int(hit)
            e[1] += 1
            e[2] += int(net)
    return out


# ──────────────────────────────────────────────────────────────
# 집계
# ──────────────────────────────────────────────────────────────

def _sum_days(daily, days, hours):
    h = n = net = 0
    for d in days:
        for hr, tracks in daily.get(d, {}).items():
            if isinstance(hr, str) and hr.isdigit():
                if int(hr) not in hours:
                    continue
            if isinstance(tracks, dict):  # 폴리 형식 {A:[...], B:[...]}
                for tr in ("A", "B"):
                    if tr in tracks:
                        v = tracks[tr]
                        h += v[0]; n += v[1]; net += v[2]
            else:  # 단일 arm 형식 [h,n,net]
                h += tracks[0]; n += tracks[1]; net += tracks[2]
    return h, n, net


def _polly_summary(polly_daily, days, track, hours):
    h = n = net = 0
    for d in days:
        for hr, tracks in polly_daily.get(d, {}).items():
            if int(hr) not in hours or track not in tracks:
                continue
            v = tracks[track]
            h += v[0]; n += v[1]; net += v[2]
    return h, n, net


def _pct(h, n):
    return f"{100 * h / n:.1f}%" if n else "-"


def _delta(a, b):
    if a[1] and b[1]:
        return f"{100 * b[0] / b[1] - 100 * a[0] / a[1]:+.1f}%p"
    return "-"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--markdown", action="store_true", help="print markdown tables")
    args = ap.parse_args()

    recs = load_jsonl("research_log.jsonl")
    polly = polly_daily(recs)
    grid = _build_grid(["openai_gpt54mini_log.jsonl", "openai_gpt54mini_nonews_log.jsonl"])
    closes = _kr_close_prices()

    arms = {
        "polly_a": ("폴리 Track A", polly, "A"),
        "polly_b": ("폴리 Track B", polly, "B"),
        "gpt_news": ("gpt-5.4-mini 뉴스포함", _arm_daily_from_log("openai_gpt54mini_log.jsonl", grid, closes), None),
        "gpt_nonews": ("gpt-5.4-mini 뉴스제외", _arm_daily_from_log("openai_gpt54mini_nonews_log.jsonl", grid, closes), None),
        "local_news": ("로컬 LLM 뉴스포함 (ok)", _local_daily("local_llm_log.jsonl", grid, closes), None),
        "local_nonews": ("로컬 LLM 뉴스제외 (ok)", _local_daily("local_llm_nonews_log.jsonl", grid, closes), None),
    }

    all_days = sorted(polly.keys())
    v1_days = [d for d in all_days if V1_START <= d <= V1_END]
    v2_days = [d for d in all_days if d >= V2_START]
    print(f"V1 days ({len(v1_days)}): {', '.join(v1_days)}")
    print(f"V2 days ({len(v2_days)}): {', '.join(v2_days)}")
    if not v2_days:
        print("V2 데이터 없음")
        return

    for label, hours in (("정규장 09:00~15:00", REGULAR_HOURS), ("수급 유효 10:00~15:00", ELIGIBLE_HOURS)):
        print(f"\n## {label}")
        print("| 참가자 | V1 방향 | V2 방향 | Δ | V1 실수익/방어 | V2 실수익/방어 |")
        print("| --- | --- | --- | --- | --- | --- |")
        for key, (name, daily, track) in arms.items():
            if track:
                a = _polly_summary(polly, v1_days, track, hours)
                b = _polly_summary(polly, v2_days, track, hours)
            else:
                a = _sum_days(daily, v1_days, hours)
                b = _sum_days(daily, v2_days, hours)
            if a[1] == 0 and b[1] == 0:
                continue
            print(f"| {name} | {a[0]}/{a[1]} ({_pct(a[0], a[1])}) | {b[0]}/{b[1]} ({_pct(b[0], b[1])}) | {_delta(a, b)} "
                  f"| {a[2]}/{a[1]} ({_pct(a[2], a[1])}) | {b[2]}/{b[1]} ({_pct(b[2], b[1])}) |")

    # 가집계 커버리지 (gpt 로그 기준)
    print("\n## 가집계 커버리지 (gpt-5.4-mini 뉴스 로그, V2 일자)")
    cov = defaultdict(list)
    for r in load_jsonl("openai_gpt54mini_log.jsonl"):
        ts = r.get("timestamp_kst", "")
        if ts[:10] not in v2_days:
            continue
        inp = r.get("input_summary") or {}
        hr = int(ts[11:13])
        if hr in REGULAR_HOURS:
            cov[hr].append((
                bool(inp.get("supply_data_included")),
                inp.get("supply_coverage"),
                inp.get("supply_slot") or "",
            ))
    for hr in sorted(cov):
        vals = cov[hr]
        inc = sum(1 for v in vals if v[0])
        covs = [v[1] for v in vals if isinstance(v[1], (int, float))]
        slots = sorted({v[2] for v in vals if v[2]})
        print(f"- {hr:02d}시 라운드: supply {inc}/{len(vals)}회, coverage 평균 "
              f"{(sum(covs) / len(covs)) if covs else 0:.0f}/50, slot {slots}")

    # 로컬 replay가 소스 프롬프트를 그대로 쓰는지 확인
    try:
        g = {r.get("run_id"): r for r in load_jsonl("openai_gpt54mini_log.jsonl")}
        loc = [r for r in load_jsonl("local_llm_log.jsonl")
               if r.get("experiment_phase") == "v2_provisional_supply"]
        same = sum(
            1 for r in loc
            if (g.get(r.get("source_run_id")) or {}).get("hashes", {}).get("prompt_sha256")
            == r.get("prompt_sha256")
        )
        print(f"\n- 로컬 LLM replay v2 레코드 {len(loc)}건 중 원본과 prompt_sha256 동일: {same}/{len(loc)}")
    except Exception as e:  # noqa: BLE001
        print("local prompt check skipped:", e)


if __name__ == "__main__":
    main()
