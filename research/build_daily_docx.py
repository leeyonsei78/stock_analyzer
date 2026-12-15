#!/usr/bin/env python3
"""하루치 주식 1시간 단위 추천·검증 일지를 Word(.docx)로 만들어 날짜별로 보관한다.

재현성 심사 대비용: 각 날짜의 research_log.jsonl 원자료 레코드(폴리 Track A/B 추천·1시간 검증·
다일 종가 검증)를 그대로 옮기고, 데이터 지문(레코드 SHA-256·스냅샷 파일 해시)을 붙인다.

사용:
  python3 research/build_daily_docx.py --date 2026-12-15
  python3 research/build_daily_docx.py --all            # research_log에 있는 모든 날짜
  python3 research/build_daily_docx.py --latest         # 마지막 날짜

출력: research/daily_reports/YYYY-MM-DD_stock_daily.docx
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Pt, Cm

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
OUT_DIR = os.path.join(HERE, "daily_reports")

WEEKDAY_KO = ["월", "화", "수", "목", "금", "토", "일"]


def load_jsonl(name):
    with open(os.path.join(DATA, name), encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def _frac(v):
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return int(v)
    m = re.match(r"\s*(\d+)", str(v))
    return int(m.group(1)) if m else None


def block_counts(obj):
    """검증 블록 → (hits, total, net|None). 여러 스키마를 모두 받는다."""
    if not isinstance(obj, dict):
        return None
    for k in ("direction_hits", "direction_hit", "hit_direction", "dir_hits", "direction_defense_hit"):
        if obj.get(k) is not None:
            h = _frac(obj[k])
            if h is None:
                continue
            tot = obj.get("total") or (re.search(r"/\s*(\d+)", str(obj[k])).group(1)
                                       if "/" in str(obj[k]) else None)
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
            h += int(bool(hv)); n += 1
            nv = it.get("net_hit", it.get("real_profit_hit", it.get("real_hit")))
            if nv is not None:
                net += int(bool(nv)); has_net = True
        if n:
            return (h, n, net if has_net else None)
    return None


def _avg(obj):
    for k in ("buy_avg_pct", "buy_avg_return_pct", "avg_buy_pct", "buy_avg",
              "avg_return_pct", "all_avg_pct", "avg_all_pct", "all_avg"):
        if isinstance(obj.get(k), (int, float)):
            return float(obj[k])
    return None


def _alpha(obj):
    for k in ("alpha_vs_kospi_pp", "alpha_vs_sp500_pp", "alpha_vs_benchmark_pctp",
              "alpha_pct_p", "alpha_pctp", "alpha_pp", "alpha_pct"):
        if isinstance(obj.get(k), (int, float)):
            return float(obj[k])
    return None


def _fmt_pct(x):
    return f"{x:+.2f}%"


def verification_lines(rec):
    """레코드의 검증 블록을 'Track A — 방향 4/5 · 실수익 4/5 · 매수 +0.66% · Alpha +1.87%p' 로."""
    out = []
    for k, v in rec.items():
        kl = k.lower()
        if "verif" not in kl or not isinstance(v, dict):
            continue
        # 1) track_a / track_b 직접
        if ("track_a" in v or "track_b" in v) and not any(x in v for x in ("details", "details_a")):
            for tr in ("track_a", "track_b"):
                if isinstance(v.get(tr), dict):
                    c = block_counts(v[tr])
                    if c:
                        out.append(_fmt_count_line(tr, c, v[tr]))
            continue
        # 2) 공통
        if "track_a_and_b_common" in v or "track_a_b_common" in v:
            c = block_counts(v.get("track_a_and_b_common") or v.get("track_a_b_common"))
            if c:
                out.append(_fmt_count_line("A·B 공통", c, v.get("track_a_and_b_common") or v.get("track_a_b_common") or v))
            continue
        # 3) verifications 딕셔너리(여러 라운드)
        if k == "verifications":
            for kk, vv in v.items():
                if not isinstance(vv, dict):
                    continue
                if kk.endswith("_track_a") or kk.endswith("_track_b"):
                    c = block_counts(vv)
                    if c:
                        out.append(f"{kk[:16]} … {_fmt_count_line('A' if kk.endswith('_a') else 'B', c, vv)}")
                elif "track_a" in vv or "track_b" in vv:
                    for tr in ("track_a", "track_b"):
                        if isinstance(vv.get(tr), dict):
                            c = block_counts(vv[tr])
                            if c:
                                out.append(f"[{kk}] {_fmt_count_line(tr, c, vv[tr])}")
                else:
                    c = block_counts(vv)
                    if c:
                        lbl = kk[11:16] if len(kk) >= 16 else kk
                        out.append(f"[{lbl}] {_fmt_count_line('Track A', c, vv)}")
            continue
        # 4) 그 외 블록(단일 track 공통 형식)
        c = block_counts(v)
        if c:
            out.append(_fmt_count_line(k, c, v))
    return out


def _fmt_count_line(name, c, obj):
    h, n, net = c
    s = f"{name} — 방향 {h}/{n}"
    if n:
        s += f" ({100 * h / n:.1f}%)"
    if net is not None:
        s += f" · 실수익/방어 {net}/{n}"
    av = _avg(obj)
    if av is not None:
        s += f" · 매수 평균 {_fmt_pct(av)}"
    al = _alpha(obj)
    if al is not None:
        s += f" · Alpha {al:+.2f}%p"
    return s


def pick_rows(rec, track):
    """트랙의 추천 목록 → list of (종목, 의견, 기준가, 근거)."""
    if track == "B":
        arr = rec.get("universe_50_picks") or []
    else:
        arr = rec.get("picks") or rec.get("track_a_picks") or []
    out = []
    for p in arr:
        if not isinstance(p, dict):
            continue
        name = p.get("name") or ""
        tk = p.get("ticker") or ""
        action = p.get("action") or p.get("opinion") or p.get("op") or ""
        price = p.get("price") or p.get("base_price") or p.get("ref_price") or p.get("base")
        reason = p.get("reason") or p.get("rationale") or ""
        out.append((f"{name} ({tk})", str(action), f"{price:,}" if isinstance(price, (int, float)) else str(price or ""), str(reason)))
    return out


def index_text(rec):
    idx = rec.get("indices")
    if not isinstance(idx, dict):
        return ""
    parts = []
    for name, v in idx.items():
        if isinstance(v, dict):
            lvl = v.get("level") or v.get("price")
            pct = v.get("change_pct", v.get("day_change_pct", v.get("day_pct")))
            if lvl is not None:
                s = f"{name} {lvl:,.2f}" if isinstance(lvl, (int, float)) else f"{name} {lvl}"
                if isinstance(pct, (int, float)):
                    s += f" ({pct:+.2f}%)"
                parts.append(s)
    return " · ".join(parts)


def set_cell(cell, text, bold=False, size=8.5):
    cell.text = ""
    p = cell.paragraphs[0]
    run = p.add_run(str(text))
    run.bold = bold
    run.font.size = Pt(size)
    return cell


def add_table(doc, header, rows, widths=None):
    if not rows:
        return
    t = doc.add_table(rows=1, cols=len(header))
    t.style = "Light Grid Accent 1"
    hdr = t.rows[0].cells
    for i, h in enumerate(header):
        set_cell(hdr[i], h, bold=True, size=8.5)
    for r in rows:
        cells = t.add_row().cells
        for i, val in enumerate(r):
            set_cell(cells[i], val)
    if widths:
        for row in t.rows:
            for i, w in enumerate(widths):
                row.cells[i].width = Cm(w)
    return t


def snapshot_hashes(date_iso: str):
    """그 날짜의 스냅샷 파일(이름·해시)."""
    comp = date_iso.replace("-", "")
    out = []
    snapdir = os.path.join(DATA, "snapshots")
    for root, _, files in os.walk(snapdir):
        for f in files:
            if f.endswith(".json") and (date_iso in f or date_iso in root or comp in f):
                p = os.path.join(root, f)
                h = hashlib.sha256(open(p, "rb").read()).hexdigest()[:16]
                out.append((os.path.relpath(p, DATA), h))
    return sorted(out)


def build(date_iso: str, out_dir: str = OUT_DIR):
    all_rows = load_jsonl("research_log.jsonl")
    rows = [r for r in all_rows if r.get("timestamp_kst", "")[:10] == date_iso]
    if not rows:
        print("no records for", date_iso)
        return None

    wd = WEEKDAY_KO[dt.date.fromisoformat(date_iso).weekday()]
    doc = Document()
    st = doc.styles["Normal"]
    st.font.name = "Malgun Gothic"
    st.font.size = Pt(9.5)
    st.element.rPr.rFonts.set(qn("w:eastAsia"), "Malgun Gothic")
    for s in doc.sections:
        s.left_margin = s.right_margin = Cm(1.6)

    # 제목
    t = doc.add_heading(f"주식 1시간 단위 분석 일지 — {date_iso} ({wd})", level=0)
    p = doc.add_paragraph()
    p.add_run("출처: leeyonsei78/stock_analyzer research/data/research_log.jsonl · "
              "프롬프트 v2-alpha-filter · 폴리 Track A(전체 시장)·Track B(고정 50종목)")
    p.add_run(f"\n생성: {dt.datetime.now().strftime('%Y-%m-%d %H:%M')} KST · 레코드 {len(rows)}개")

    # 시장 요약
    kr = [r for r in rows if "US" not in r.get("market", "")]
    us = [r for r in rows if "US" in r.get("market", "")]
    doc.add_heading("1. 시장 요약", level=1)
    for label, grp in (("국내 (KR)", kr), ("해외 (US)", us)):
        if not grp:
            continue
        last = grp[-1]
        txt = index_text(last)
        if txt:
            doc.add_paragraph(f"{label} 마감 기준: {txt}")

    # 국내
    doc.add_heading("2. 국내 정규장 — 시간대별 추천과 1시간 검증", level=1)
    _add_region(doc, kr)

    # 해외
    doc.add_heading("3. 해외(미국) 정규장 — 시간대별 추천과 1시간 검증", level=1)
    _add_region(doc, us)

    # 다일 종가 검증
    doc.add_heading("4. 다일 종가 검증 (기록된 것)", level=1)
    found_lt = False
    for r in rows:
        for k, v in r.items():
            if "long_term" in k.lower() or "multiday" in k.lower():
                found_lt = True
                doc.add_paragraph(f"[{r['timestamp_kst'][11:16]}] {k}: " + json.dumps(v, ensure_ascii=False)[:1500])
    if not found_lt:
        doc.add_paragraph("이 날짜 기록에 다일 검증 블록은 없습니다.")

    # 재현성
    doc.add_heading("5. 재현성 — 데이터 지문", level=1)
    blob = "\n".join(json.dumps(r, ensure_ascii=False, sort_keys=True) for r in rows).encode("utf-8")
    doc.add_paragraph(f"research_log.jsonl 레코드 {len(rows)}개 일괄 SHA-256: {hashlib.sha256(blob).hexdigest()}")
    doc.add_paragraph("레코드 시각: " + ", ".join(r["timestamp_kst"][11:16] for r in rows))
    snaps = snapshot_hashes(date_iso)
    if snaps:
        doc.add_paragraph("원시 스냅샷(일부 해시):")
        for name, h in snaps[:20]:
            doc.add_paragraph(f"• {name} — sha256 {h}…", style="List Bullet")
    doc.add_paragraph("재현: python3 research/verify_reproducibility.py --strict  · "
                      "research/data/data_manifest.json 참조")

    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, f"{date_iso}_stock_daily.docx")
    doc.save(out)
    print("saved", out, f"({os.path.getsize(out):,} bytes)")
    return out


def _add_region(doc, grp):
    for r in grp:
        hm = r["timestamp_kst"][11:16]
        head = f"{hm} · {r.get('market', '')}" + (f" ({r.get('session')})" if r.get("session") else "")
        doc.add_heading(head, level=2)
        ix = index_text(r)
        if ix:
            doc.add_paragraph(ix)
        a = pick_rows(r, "A")
        b = pick_rows(r, "B")
        if a:
            doc.add_paragraph("Track A (전체 시장)", style="Intense Quote")
            add_table(doc, ["종목", "의견", "기준가", "근거"], a, widths=[3.2, 1.7, 1.5, 10.5])
        if b:
            same = b == a
            if not same:
                doc.add_paragraph("Track B (고정 50종목)", style="Intense Quote")
                add_table(doc, ["종목", "의견", "기준가", "근거"], b, widths=[3.2, 1.7, 1.5, 10.5])
        lines = verification_lines(r)
        if lines:
            doc.add_paragraph("검증: " + " | ".join(lines))
        hl = r.get("news_headlines") or r.get("headlines")
        if hl:
            doc.add_paragraph("헤드라인: " + " / ".join(str(x)[:120] for x in hl[:3]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--latest", action="store_true")
    ap.add_argument("--out-dir", default=OUT_DIR)
    args = ap.parse_args()

    rows = load_jsonl("research_log.jsonl")
    dates = sorted({r["timestamp_kst"][:10] for r in rows})
    targets = dates if args.all else [args.date or (dates[-1] if args.latest or not args.date else None)]
    for d in targets:
        if d:
            build(d, args.out_dir)


if __name__ == "__main__":
    main()
