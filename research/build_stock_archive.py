#!/usr/bin/env python3
"""research_log.jsonl → 주식 분석 아카이브 미니앱(HTML) 데이터 빌더.

국내(KR) / 국외(US)를 분리해, 날짜별·시간대별 추천(종목·의견·기준가·근거)과
1시간 뒤 검증(방향 적중·실수익/방어)을 한 화면에서 훑을 수 있는 JSON을 만든다.

사용:
  python3 research/build_stock_archive.py            # JSON 요약을 stdout으로
  python3 research/build_stock_archive.py --write    # mini-apps/stock-archive/index.html에 주입
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re

import supply_effect_analysis as sea

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_HTML = os.path.normpath(os.path.join(HERE, "..", "..", "mini-apps", "stock-archive", "index.html"))
WD = ["월", "화", "수", "목", "금", "토", "일"]


def _picks(rec, track):
    arr = (rec.get("universe_50_picks") or []) if track == "B" else (rec.get("picks") or rec.get("track_a_picks") or [])
    out = []
    for p in arr:
        if not isinstance(p, dict):
            continue
        out.append({
            "n": str(p.get("name") or ""),
            "t": str(p.get("ticker") or ""),
            "op": str(p.get("action") or p.get("opinion") or p.get("op") or ""),
            "px": p.get("price") or p.get("base_price") or p.get("ref_price") or p.get("base"),
            "why": str(p.get("reason") or p.get("rationale") or "")[:120],
        })
    return out


def _same(a, b):
    """Track A·B가 같은 픽인지(종목·의견만 비교)."""
    ka = [(x["t"], x["op"]) for x in a]
    kb = [(x["t"], x["op"]) for x in b]
    return ka == kb


def _dedupe_rounds(recs):
    """같은 시각(KST HH)에 레코드가 여럿이면 마지막(최신)을 남긴다."""
    by = {}
    for r in recs:
        hh = r["timestamp_kst"][11:13]
        by[hh] = r
    return [by[k] for k in sorted(by)]


def _us_vmap(us_recs, day):
    """해외 기록에 여러 이름으로 흩어진 1시간 검증 블록을 '라운드 시각(HH) → [hits,total]'로."""
    vmap = {}
    dayd = dt.date.fromisoformat(day)
    for r in us_recs:
        hh = r["timestamp_kst"][11:13]
        for k, vv in r.items():
            kl = k.lower()
            if "verif" not in kl or not isinstance(vv, dict):
                continue
            if kl == "verifications":
                for kk, b in vv.items():
                    if not isinstance(b, dict) or str(b.get("type", "")) not in ("1h", "1h_close"):
                        continue
                    if "T" in kk and kk[:10] == day:
                        c = sea.block_counts(b)
                        if c:
                            vmap[kk[11:13]] = [c[0], c[1], c[2]]
                continue
            t = vv.get("target_timestamp_kst") or vv.get("target_timestamp")
            hr = None
            if isinstance(t, str) and t[:10] == day:
                hr = t[11:13]
            elif isinstance(vv.get("verified_at_kst"), str):
                try:
                    vt = dt.datetime.fromisoformat(vv["verified_at_kst"]) - dt.timedelta(hours=1)
                    hr = vt.strftime("%H") if vt.date() == dayd else None
                except ValueError:
                    hr = None
            elif kl in ("verification_1h", "1h_verification"):
                hr = hh
            if hr:
                c = sea.block_counts(vv)
                if c:
                    vmap[hr] = [c[0], c[1], c[2]]
    return vmap


def build_data():
    recs = sea.load_jsonl("research_log.jsonl")
    polly = sea.polly_daily(recs)  # {day: {hour: {A:[h,n,net], B:[...]}}}

    kr_all, us_all = {}, {}
    for r in recs:
        day = r["timestamp_kst"][:10]
        mk = "US" if "US" in r.get("market", "") else "KR"
        (us_all if mk == "US" else kr_all).setdefault(day, []).append(r)

    # ── 국내
    kr_days = []
    for day in sorted(kr_all):
        rounds = []
        for r in _dedupe_rounds(kr_all[day]):
            hm = r["timestamp_kst"][11:16]
            hh = hm[:2]
            a = _picks(r, "A")
            b = _picks(r, "B")
            if not a and not b:
                continue
            v = polly.get(day, {}).get(hh, {})
            rounds.append({
                "hm": hm,
                "mk": r.get("market", "KR"),
                "a": a,
                "b": [] if (not b or _same(a, b)) else b,
                "vA": v.get("A") or None,
                "vB": v.get("B") or None,
            })
        if rounds:
            d = dt.date.fromisoformat(day)
            kr_days.append({"d": day, "wd": WD[d.weekday()], "rounds": rounds})

    # ── 해외 (Track A 단일)
    us_days = []
    for day in sorted(us_all):
        vmap = _us_vmap(us_all[day], day)
        rounds = []
        for r in _dedupe_rounds(us_all[day]):
            hm = r["timestamp_kst"][11:16]
            a = _picks(r, "A")
            if not a:
                continue
            rounds.append({"hm": hm, "mk": "US", "a": a, "b": [], "vA": vmap.get(hm[:2])})
        if rounds:
            d = dt.date.fromisoformat(day)
            us_days.append({"d": day, "wd": WD[d.weekday()], "rounds": rounds})

    return {
        "generated": dt.datetime.now().strftime("%Y-%m-%d %H:%M KST"),
        "kr": kr_days,
        "us": us_days,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true", help="index.html의 __DATA__ 자리에 주입")
    ap.add_argument("--html", default=DEFAULT_HTML)
    ap.add_argument("--out", default=None, help="JSON 저장(선택)")
    args = ap.parse_args()

    data = build_data()
    blob = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    print(f"kr days={len(data['kr'])} us days={len(data['us'])} json_bytes={len(blob.encode())}")
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(blob)
    if args.write:
        tpl = open(args.html, encoding="utf-8").read()
        if "__DATA__" in tpl:
            out = tpl.replace("__DATA__", blob)
        else:
            m = re.search(r'(<script id="sa-data" type="application/json">)(.*?)(</script>)', tpl, re.S)
            if not m:
                raise SystemExit("no __DATA__ marker or sa-data script tag in template")
            out = tpl[:m.start(2)] + "\n" + blob + "\n" + tpl[m.end(2):]
        with open(args.html, "w", encoding="utf-8") as f:
            f.write(out)
        print("wrote", args.html, os.path.getsize(args.html), "bytes")


if __name__ == "__main__":
    main()
