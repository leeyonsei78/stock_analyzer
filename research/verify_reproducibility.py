#!/usr/bin/env python3
"""research/verify_reproducibility.py — 연구 로그 재현성·무결성 검증기.

역할(단일 진실 기준, single source of truth)
  1) 대상 원자료의 JSON 문법 오류·타임스탬프 중복·단조 증가 여부를 검사한다.
  2) 파일별 건수·최초/최종 시각·SHA-256 해시를 계산하고, 이전 매니페스트와 비교해
     "추가(append)만 있었는지 / 내용이 다시 쓰였는지"를 판정한다.
  3) research_log.jsonl 의 1시간 뒤 검증을 요약 필드가 아니라 종목 단위 원시 관측
     (기준가·현재가·등락률·의견)에서 다시 계산해 Track A / Track B 성과를 낸다.
  4) --write-manifest 로 research/data/data_manifest.json 을 갱신한다.

사용법
  python3 research/verify_reproducibility.py                    # 검증 + 요약 출력
  python3 research/verify_reproducibility.py --write-manifest    # 매니페스트 갱신
  python3 research/verify_reproducibility.py --strict            # append-only 위반도 실패로 처리
  python3 research/verify_reproducibility.py --json              # 요약을 JSON으로 출력

표준 라이브러리만 사용한다(연구 로그 검증이 외부 패키지 설치에 의존하지 않도록).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path

KST = timezone(timedelta(hours=9))

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "research" / "data"
SNAPSHOT_DIR = DATA_DIR / "snapshots"
MANIFEST_PATH = DATA_DIR / "data_manifest.json"

# V3 공통 유틸리티 (2026-12-19): 슬롯 ID · 스냅샷 V3 검증기
RESEARCH_DIR = Path(__file__).resolve().parent
if str(RESEARCH_DIR) not in sys.path:
    sys.path.insert(0, str(RESEARCH_DIR))
import slot_utils  # noqa: E402
import snapshot_writer  # noqa: E402

# V3 본 실험 시작: 2027년 첫 거래일 (1/1 신정·1/2~3 주말 → 1/4 월요일) 00:00 KST
V3_START_TS = "2027-01-04T00:00:00+09:00"
SNAPSHOT_V3_START_DATE = "2027-01-04"
# research_log(폴리)에서 EW-50 벤치마크가 필수인 국내 정규장 계열 market 라벨
KR_BENCHMARK_MARKETS = {"KR", "KR_REGULAR", "KR_OPEN", "KR_MIDDAY", "KR_CLOSE"}

# 검증 대상 원자료(경로는 저장소 루트 기준 상대 경로)
TARGET_FILES = [
    "research/data/research_log.jsonl",
    "research/data/openai_gpt54mini_log.jsonl",
    "research/data/openai_gpt54mini_nonews_log.jsonl",
    "research/data/local_llm_log.jsonl",
    "research/data/local_llm_nonews_log.jsonl",
]
UNIVERSE_PATH = "research/universe_50.json"

SCHEMA_VERSION = "1.0"


# ---------------------------------------------------------------------------
# 공통 유틸
# ---------------------------------------------------------------------------
def kst_now() -> datetime:
    return datetime.now(KST)


def to_kst_iso(dt: datetime) -> str:
    return dt.astimezone(KST).replace(microsecond=0).isoformat()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_ts(value):
    """ISO-8601 문자열을 KST aware datetime으로. 해석 불가면 None."""
    if not isinstance(value, str) or not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=KST)
    return dt.astimezone(KST)


def as_number(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.replace(",", "").strip())
        except ValueError:
            return None
    return None


def git_head() -> str | None:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    out_text = (out.stdout or "").strip()
    return out_text or None


# ---------------------------------------------------------------------------
# 1) JSONL 검사
# ---------------------------------------------------------------------------
def read_jsonl(path: Path):
    """(records, line_bytes, errors) 반환. errors: [{'line': n, 'error': str, 'preview': str}]"""
    raw = path.read_bytes()
    lines = raw.split(b"\n")
    records, errors = [], []
    for idx, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            errors.append(
                {
                    "line": idx,
                    "error": str(exc),
                    "preview": line.decode("utf-8", "replace")[:160],
                }
            )
            continue
        if not isinstance(obj, dict):
            errors.append(
                {
                    "line": idx,
                    "error": "최상위가 JSON 객체가 아님 (%s)" % type(obj).__name__,
                    "preview": line.decode("utf-8", "replace")[:160],
                }
            )
            continue
        records.append(obj)
    kept_lines = [ln for ln in lines if ln.strip()]
    return records, kept_lines, errors


def check_timestamps(records):
    """timestamp_kst 우선, 없으면 source_timestamp_kst. 중복·단조성 검사."""
    parsed, missing = [], []
    for i, rec in enumerate(records):
        raw = rec.get("timestamp_kst") or rec.get("source_timestamp_kst")
        dt = parse_ts(raw)
        if dt is None:
            missing.append({"record_index": i, "timestamp_kst": raw})
        parsed.append((i, raw, dt))

    seen, duplicates = {}, []
    for i, raw, dt in parsed:
        if dt is None:
            continue
        key = dt.isoformat()
        if key in seen:
            duplicates.append(
                {"timestamp_kst": key, "record_indexes": [seen[key], i]}
            )
        else:
            seen[key] = i

    violations = []
    prev = None
    for i, raw, dt in parsed:
        if dt is None:
            continue
        if prev is not None and dt <= prev[1]:
            violations.append(
                {
                    "record_index": i,
                    "previous_index": prev[0],
                    "timestamp_kst": dt.isoformat(),
                    "previous_timestamp_kst": prev[1].isoformat(),
                    "kind": "duplicate" if dt == prev[1] else "backwards",
                }
            )
        prev = (i, dt)

    valid = [dt for _, _, dt in parsed if dt is not None]
    field_used = "timestamp_kst" if all(r.get("timestamp_kst") for r in records) else "source_timestamp_kst"
    return {
        "timestamp_field": field_used,
        "missing_timestamps": missing,
        "duplicate_timestamps": duplicates,
        "order_violations": violations,
        "first_timestamp_kst": to_kst_iso(valid[0]) if valid else None,
        "last_timestamp_kst": to_kst_iso(valid[-1]) if valid else None,
    }


def prefix_sha256(lines, count: int) -> str:
    """앞에서 count개 레코드까지의 해시(줄바꿈 정규화). 과거 레코드 변경 탐지용."""
    if count <= 0:
        return sha256_bytes(b"")
    chunk = b"\n".join(ln.rstrip(b"\r") for ln in lines[:count])
    return sha256_bytes(chunk)


def append_only_state(path: Path, lines, previous: dict | None):
    """이전 매니페스트 대비 추가만 있었는지 판정.

    이전 매니페스트에 기록된 '앞 N건 접두 해시(prefix_sha256)'와 현재 파일의
    앞 N건 해시를 비교하므로, 중간 레코드가 하나라도 다시 쓰이면 잡힌다.
    (구버전 매니페스트처럼 접두 해시가 없으면 마지막 줄 해시로 대체 판정.)
    """
    if not previous:
        return {"status": "initial", "detail": "이전 매니페스트 없음(최초 기준선)"}
    prev_count = previous.get("record_count", previous.get("records"))
    prev_sha = previous.get("sha256")
    now_sha = sha256_file(path)
    if prev_sha and prev_sha == now_sha:
        return {"status": "unchanged", "detail": "이전 검증 이후 변경 없음"}
    if not isinstance(prev_count, int) or prev_count < 0:
        return {"status": "unknown", "detail": "이전 매니페스트에 건수 정보 없음"}
    if len(lines) < prev_count:
        return {
            "status": "truncated",
            "detail": "건수가 줄어듦(%d → %d): 삭제·재작성 흔적" % (prev_count, len(lines)),
        }
    if prev_count == 0:
        return {"status": "append_only_ok", "detail": "0건 기준선에서 %d건으로 증가" % len(lines)}

    prev_prefix = previous.get("prefix_sha256")
    if prev_prefix:
        if prefix_sha256(lines, prev_count) == prev_prefix:
            return {
                "status": "append_only_ok",
                "detail": "기존 %d건 접두 해시 일치 → 기존 레코드 불변, %d건 추가"
                % (prev_count, len(lines) - prev_count),
            }
        return {
            "status": "rewritten",
            "detail": "기존 %d건 접두 해시 불일치 → 과거 레코드가 다시 쓰였다" % prev_count,
        }

    prev_last = previous.get("last_record_sha256")
    if prev_last and sha256_bytes(lines[prev_count - 1].rstrip(b"\r")) == prev_last:
        return {
            "status": "append_only_ok",
            "detail": "기존 %d건의 마지막 줄 해시 일치(접두 해시 없음) → 추가만 발생" % prev_count,
        }
    if prev_last:
        return {
            "status": "rewritten",
            "detail": "기존 %d번째 줄 해시 불일치 → 과거 레코드가 다시 쓰였다" % prev_count,
        }
    return {"status": "unknown", "detail": "이전 매니페스트에 접두 해시 없음"}


def inspect_jsonl(rel_path: str, previous_files: dict) -> dict:
    path = ROOT / rel_path
    info = {"path": rel_path, "kind": "jsonl", "exists": path.exists()}
    if not path.exists():
        info.update(
            {
                "ok": False,
                "error": "파일 없음",
                "records": 0,
                "json_errors": [],
                "sha256": None,
            }
        )
        return info

    records, lines, errors = read_jsonl(path)
    ts = check_timestamps(records)
    last_line_sha = sha256_bytes(lines[-1].rstrip(b"\r")) if lines else None

    info.update(
        {
            "bytes": path.stat().st_size,
            "records": len(records),
            "json_errors": errors,
            "json_error_count": len(errors),
            "timestamp_field": ts["timestamp_field"],
            "first_timestamp_kst": ts["first_timestamp_kst"],
            "last_timestamp_kst": ts["last_timestamp_kst"],
            "missing_timestamps": ts["missing_timestamps"],
            "duplicate_timestamps": ts["duplicate_timestamps"],
            "duplicate_count": len(ts["duplicate_timestamps"]),
            "order_violations": ts["order_violations"],
            "monotonic_increasing": not ts["order_violations"],
            "sha256": sha256_file(path),
            "prefix_sha256": prefix_sha256(lines, len(lines)),
            "last_record_sha256": last_line_sha,
            "append_only": append_only_state(path, lines, previous_files.get(rel_path)),
        }
    )
    info["ok"] = not errors and not ts["duplicate_timestamps"] and not ts["order_violations"]
    return info


def inspect_json_doc(rel_path: str, previous_files: dict) -> dict:
    path = ROOT / rel_path
    info = {"path": rel_path, "kind": "json", "exists": path.exists()}
    if not path.exists():
        info.update({"ok": False, "error": "파일 없음", "sha256": None})
        return info
    raw = path.read_bytes()
    try:
        doc = json.loads(raw.decode("utf-8"))
        error = None
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        doc, error = None, str(exc)

    entry = {
        "bytes": len(raw),
        "json_error": error,
        "sha256": sha256_bytes(raw),
    }
    if isinstance(doc, dict) and isinstance(doc.get("stocks"), list):
        entry["universe_count"] = len(doc.get("stocks") or [])
        entry["declared_count"] = doc.get("count")
        entry["universe_tickers"] = len({s.get("ticker") for s in doc["stocks"] if isinstance(s, dict)})
        entry["synced_at"] = doc.get("synced_at")
        entry["count_consistent"] = entry["universe_count"] == doc.get("count")
    prev = previous_files.get(rel_path) or {}
    if prev.get("sha256") and error is None:
        entry["changed_since_previous"] = prev["sha256"] != entry["sha256"]
    info.update(entry)
    info["ok"] = error is None
    return info


# ---------------------------------------------------------------------------
# 2) Track A / Track B 1시간 검증 재계산
# ---------------------------------------------------------------------------
ONEH_PATH_RE = re.compile(r"(^|[/_])(prev[_-]?1h|1h)([/_]|$)", re.IGNORECASE)
ARM_PATH_RE = re.compile(r"(gpt|openai|local_llm|nonews|news_)", re.IGNORECASE)

BUY_PREFIXES = ("매수", "buy")
HOLD_PREFIXES = ("관망", "보유", "현금", "hold", "cash", "watch")

RET_FIELDS = ("ret_pct", "pct", "return_pct", "chg_pct", "change_pct", "ret")
BASE_FIELDS = ("base", "ref", "ref_price", "p0", "price_at_recommendation")
NOW_FIELDS = ("now", "close", "curr_price", "cur_price", "p1")


def first_present(item: dict, fields):
    for f in fields:
        if f in item and item[f] is not None:
            return item[f]
    return None


def classify_opinion(text):
    if not isinstance(text, str):
        return None
    t = text.strip().lower()
    for p in BUY_PREFIXES:
        if t.startswith(p.lower()):
            return "buy"
    for p in HOLD_PREFIXES:
        if t.startswith(p.lower()):
            return "hold"
    return None


def walk_blocks(node, path=""):
    """검증 블록(items/details 리스트를 가진 dict)을 (path, block, items)로 열거."""
    if isinstance(node, dict):
        items = node.get("items")
        if not isinstance(items, list) or not items:
            items = node.get("details")
        if isinstance(items, list) and items and all(isinstance(x, dict) for x in items):
            yield path, node, items
            return
        for key, val in node.items():
            child = f"{path}/{key}" if path else str(key)
            yield from walk_blocks(val, child)
    elif isinstance(node, list):
        for i, val in enumerate(node):
            yield from walk_blocks(val, f"{path}[{i}]")


def block_track(path: str):
    """블록 경로에서 실험 트랙 라벨을 판정. arm(고정 API) 블록은 None."""
    seg = path.lower()
    if ARM_PATH_RE.search(seg):
        return None
    if "track_ab" in seg or "track_a_b" in seg or "track_ab_" in seg:
        return "polly_ab"
    if "track_b" in seg or "universe50" in seg or "universe_50" in seg:
        return "track_b"
    if "track_a" in seg:
        return "track_a"
    return "polly_ab"


def build_index(records):
    """타임스탬프 → 레코드 인덱스, 그리고 유니버스 티커 집합."""
    by_time = {}
    for i, rec in enumerate(records):
        dt = parse_ts(rec.get("timestamp_kst") or rec.get("source_timestamp_kst"))
        if dt is not None:
            by_time.setdefault(dt, []).append(i)
    return by_time


def pick_list(rec, track):
    """레코드의 픽 리스트. track_b → universe_50_picks, 그 외 → track_a_picks/picks/recommendations."""
    candidates = (
        ("universe_50_picks", "universe_50_picks_matches_track_a")
        if track == "track_b"
        else ("track_a_picks", "picks", "recommendations")
    )
    for key in candidates:
        val = rec.get(key)
        if isinstance(val, list):
            return [p for p in val if isinstance(p, dict)]
        if isinstance(val, str) and val == "same_as_picks":
            alt = rec.get("picks")
            if isinstance(alt, list):
                return [p for p in alt if isinstance(p, dict)]
    return []


def opinion_from_picks(picks, ticker):
    for p in picks:
        if p.get("ticker") == ticker:
            return p.get("opinion") or p.get("action")
    return None


def target_record_index(block, rec, rec_dt, by_time):
    """검증 블록이 가리키는 원본 픽 레코드의 인덱스(추정)."""
    for key in ("target_timestamp_kst", "target_timestamp"):
        dt = parse_ts(block.get(key))
        if dt is not None and dt in by_time:
            return by_time[dt][0]
    if rec_dt is not None:
        dt = rec_dt - timedelta(hours=1)
        if dt in by_time:
            return by_time[dt][0]
    return None


def summarize_items(rows):
    """종목 단위 재계산 결과를 집계."""
    n_items = len(rows)
    observed = [r for r in rows if r["ret_pct"] is not None]
    with_dir = [r for r in rows if r["direction_hit"] is not None]
    dir_hits = sum(1 for r in with_dir if r["direction_hit"])
    buys = [r for r in rows if r["side"] == "buy" and r["ret_pct"] is not None]
    buy_net = sum(1 for r in buys if r["ret_pct"] > 0.2)
    holds = [r for r in rows if r["side"] == "hold" and r["ret_pct"] is not None]
    hold_defense = sum(1 for r in holds if r["ret_pct"] <= 0.0)
    avg_raw = sum(r["ret_pct"] for r in observed) / len(observed) if observed else None
    # 프로토콜 §3: 관망(현금)은 시장 노출 0 → 포트폴리오 수익률 기여 0.00%
    portfolio = [(r["ret_pct"] if r["side"] == "buy" else 0.0) for r in rows if r["side"] in ("buy", "hold") and (r["side"] == "hold" or r["ret_pct"] is not None)]
    avg_portfolio = sum(portfolio) / len(portfolio) if portfolio else None

    def rate(num, den):
        return round(num / den * 100, 1) if den else None

    return {
        "items": n_items,
        "returns_observed": len(observed),
        "returns_recomputed_from_prices": sum(1 for r in rows if r["ret_source"] == "price"),
        "direction_denominator": len(with_dir),
        "direction_hits": dir_hits,
        "direction_rate_pct": rate(dir_hits, len(with_dir)),
        "buy_items": len(buys),
        "buy_net_hits": buy_net,
        "buy_net_rate_pct": rate(buy_net, len(buys)),
        "hold_items": len(holds),
        "hold_defense_hits": hold_defense,
        "hold_defense_rate_pct": rate(hold_defense, len(holds)),
        "avg_return_pct": round(avg_raw, 4) if avg_raw is not None else None,
        "avg_return_portfolio_pct": round(avg_portfolio, 4) if avg_portfolio is not None else None,
        "unresolved_opinion_items": sum(1 for r in rows if r["direction_hit"] is None),
    }


def recompute_1h(records):
    """research_log.jsonl 전체에서 1시간 검증을 종목 단위로 재계산."""
    by_time = build_index(records)
    records_track_b_matches_a = sum(
        1 for rec in records if rec.get("universe_50_picks_matches_track_a")
    )
    per_track = {"track_a": [], "track_b": [], "polly_ab": []}
    blocks_by_track = {"track_a": 0, "track_b": 0, "polly_ab": 0}
    excluded_arm = 0
    price_vs_logged_mismatch = []
    records_with_1h = set()

    for idx, rec in enumerate(records):
        rec_dt = parse_ts(rec.get("timestamp_kst") or rec.get("source_timestamp_kst"))
        for path, block, items in walk_blocks(rec):
            if not ONEH_PATH_RE.search(path):
                continue
            track = block_track(path)
            if track is None:
                excluded_arm += 1
                continue
            # 지수·요약 전용 블록(종목 없음)은 제외
            if not any(isinstance(it.get("ticker"), str) for it in items):
                continue

            blocks_by_track[track] += 1
            records_with_1h.add(idx)
            tgt_idx = target_record_index(block, rec, rec_dt, by_time)
            tgt_rec = records[tgt_idx] if tgt_idx is not None else None

            for it in items:
                ticker = it.get("ticker")
                ret_logged = as_number(first_present(it, RET_FIELDS))
                base = as_number(first_present(it, BASE_FIELDS))
                now = as_number(first_present(it, NOW_FIELDS))
                ret_price = None
                if base not in (None, 0) and now is not None:
                    ret_price = (now - base) / base * 100.0
                if ret_price is not None:
                    ret = round(ret_price, 2)
                    src = "price"
                    if ret_logged is not None and abs(ret_price - ret_logged) > 0.02:
                        price_vs_logged_mismatch.append(
                            {
                                "record_timestamp_kst": rec.get("timestamp_kst"),
                                "block": path,
                                "ticker": ticker,
                                "ret_from_prices": round(ret_price, 4),
                                "ret_logged": ret_logged,
                            }
                        )
                else:
                    ret, src = (round(ret_logged, 2) if ret_logged is not None else None), "logged"

                raw_opinion = it.get("opinion") or it.get("action")
                side = classify_opinion(raw_opinion)
                if side is None and tgt_rec is not None:
                    fallback = opinion_from_picks(pick_list(tgt_rec, track), ticker)
                    side = classify_opinion(fallback)
                    if side is not None:
                        raw_opinion = fallback

                if side is None or ret is None:
                    direction_hit = None
                elif side == "buy":
                    direction_hit = ret > 0.0
                else:
                    direction_hit = ret <= 0.0

                per_track[track].append(
                    {
                        "record_timestamp_kst": rec.get("timestamp_kst"),
                        "market": rec.get("market"),
                        "block": path,
                        "ticker": ticker,
                        "side": side,
                        "ret_pct": ret,
                        "ret_source": src,
                        "direction_hit": direction_hit,
                    }
                )

    by_label = {}
    for track, rows in per_track.items():
        if not rows:
            by_label[track] = {"blocks": 0, "items": 0}
            continue
        agg = summarize_items(rows)
        agg["blocks"] = blocks_by_track[track]
        stamps = [r["record_timestamp_kst"] for r in rows if r.get("record_timestamp_kst")]
        agg["first_timestamp_kst"] = min(stamps) if stamps else None
        agg["last_timestamp_kst"] = max(stamps) if stamps else None
        by_label[track] = agg

    # 유니버스 소속 여부로 나눈 교차 검증(라벨과 무관하게 전 블록 대상)
    universe = load_universe_tickers()
    all_rows = [r for rows in per_track.values() for r in rows]
    membership = {
        "universe_member": [r for r in all_rows if str(r["ticker"]) in universe],
        "off_universe": [r for r in all_rows if str(r["ticker"]) not in universe],
    }
    by_membership = {}
    for key, rows in membership.items():
        by_membership[key] = summarize_items(rows) if rows else {"items": 0}

    return {
        "source": "research/data/research_log.jsonl",
        "horizon": "1h",
        "rules": {
            "direction": "매수(분할)=등락률>0, 관망=등락률<=0 (보합은 관망 적중, 매수는 실패)",
            "real_profit": "매수 종목에 한해 등락률 > +0.20%(왕복 거래비용 차감) — 관망은 시장 노출 0으로 분모 제외",
            "avg_return": "관측 등락률 단순 평균(관망 포함). portfolio는 관망을 0.00%로 계산",
            "ret_source": "기준가·현재가가 모두 있으면 가격에서 재계산, 없으면 기록된 등락률 사용",
            "opinion_fallback": "종목 레코드에 의견이 없으면 1시간 전 원본 픽 레코드에서 의견 조회",
        },
        "blocks_scanned": sum(blocks_by_track.values()),
        "records_track_b_matches_a": records_track_b_matches_a,
        "records_with_1h": len(records_with_1h),
        "excluded_arm_blocks": excluded_arm,
        "by_label": by_label,
        "by_membership": by_membership,
        "price_vs_logged_mismatch": price_vs_logged_mismatch,
    }


_UNIVERSE_CACHE: set[str] | None = None


def load_universe_tickers() -> set[str]:
    global _UNIVERSE_CACHE
    if _UNIVERSE_CACHE is not None:
        return _UNIVERSE_CACHE
    path = ROOT / UNIVERSE_PATH
    tickers: set[str] = set()
    if path.exists():
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
            for s in doc.get("stocks") or []:
                if isinstance(s, dict) and s.get("ticker"):
                    tickers.add(str(s["ticker"]))
        except (OSError, json.JSONDecodeError, AttributeError):
            pass
    _UNIVERSE_CACHE = tickers
    return tickers


# ---------------------------------------------------------------------------
# 3) 원시 시세 스냅샷 인벤토리
# ---------------------------------------------------------------------------
SNAPSHOT_NAME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}/\d{4}_[A-Za-z0-9_]+\.json$")
SNAPSHOT_REQUIRED_KEYS = ("snapshot_id", "captured_at_kst", "market", "indices", "quotes")


def _snapshot_date_key(rel_in_dir: str) -> str:
    m = re.match(r"^(\d{4}-\d{2}-\d{2})", rel_in_dir)
    return m.group(1) if m else ""


def inspect_snapshots() -> dict:
    """스냅샷 인벤토리.

    V3 수정(2026-12-19):
      · schema_version == 'v3' 인 스냅샷은 `snapshot_writer.validate_v3_snapshot` 으로 **엄격 검증**하고
        하나라도 실패하면 errors 에 넣는다(→ snapshots_valid FAIL → overall_ok False).
      · schema_version 이 없는 2026년 12월 파일럿 스냅샷은 `legacy_v1` 로 분리 보관한다
        (고치지 않는다 — 프로토콜 §10.1). legacy_v1 은 오류로 세지 않는다.
      · 단, 2027-01-04 이후 이름의 스냅샷이 legacy_v1 이면 V3 기간 위반으로 오류 처리한다.
    """
    if not SNAPSHOT_DIR.exists():
        return {"exists": False, "count": 0, "v3_count": 0, "v3_valid_count": 0, "legacy_v1_count": 0,
                "files": [], "invalid": [], "legacy_v1": {"count": 0, "files": []}, "errors": ["폴더 없음"],
                "latest_benchmark": None}
    v3_valid, v3_invalid, legacy, errors = [], [], [], []
    latest_benchmark = None
    for path in sorted(SNAPSHOT_DIR.rglob("*.json")):
        rel = path.relative_to(ROOT).as_posix()
        rel_in_dir = path.relative_to(SNAPSHOT_DIR).as_posix()
        entry = {"path": rel, "bytes": path.stat().st_size, "sha256": sha256_file(path)}
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            entry["error"] = str(exc)
            errors.append(f"{rel}: {exc}")
            v3_invalid.append(entry)
            continue
        ok, snap_errors, kind = snapshot_writer.validate_snapshot(doc)
        entry["kind"] = kind
        if kind == "legacy_v1":
            if _snapshot_date_key(rel_in_dir) >= SNAPSHOT_V3_START_DATE:
                msg = f"{rel}: V3 기간 스냅샷인데 schema_version='v3' 가 없음(legacy_v1)"
                entry["error"] = msg
                errors.append(msg)
                v3_invalid.append(entry)
                continue
            entry["legacy_reason"] = "2026-12 파일럿(V1/V2) 형식 — schema_version 없음(보존, 고치지 않음)"
            legacy.append(entry)
            continue
        entry["snapshot_id"] = doc.get("snapshot_id")
        entry["captured_at_kst"] = doc.get("captured_at_kst")
        entry["slot_id"] = doc.get("slot_id")
        entry["market"] = doc.get("market")
        entry["price_basis"] = doc.get("price_basis")
        entry["quotes"] = len(doc.get("quotes") or {})
        entry["benchmark"] = doc.get("benchmark")
        if not SNAPSHOT_NAME_RE.match(rel_in_dir):
            entry["name_warning"] = "권장 파일명 규칙(YYYY-MM-DD/HHMM_MARKET.json)과 다름"
        if not ok:
            entry["missing_keys"] = snap_errors
            entry["errors"] = snap_errors
            for msg in snap_errors:
                errors.append(f"{rel}: {msg}")
            v3_invalid.append(entry)
            continue
        v3_valid.append(entry)
        if str(doc.get("market") or "").upper() in ("KR_REGULAR", "KR_CLOSE", "KR") and doc.get("benchmark"):
            cap = str(doc.get("captured_at_kst") or "")
            if latest_benchmark is None or cap >= str(latest_benchmark.get("captured_at_kst") or ""):
                latest_benchmark = {"path": rel, "captured_at_kst": cap, "slot_id": doc.get("slot_id"),
                                    **{k: doc["benchmark"].get(k) for k in
                                       ("ew50_return", "ew50_level", "ew50_n", "kospi_change_pct", "kosdaq_change_pct")}}
    return {
        "exists": True,
        "count": len(v3_valid) + len(v3_invalid) + len(legacy),
        "v3_count": len(v3_valid) + len(v3_invalid),
        "v3_valid_count": len(v3_valid),
        "legacy_v1_count": len(legacy),
        "files": v3_valid,
        "invalid": v3_invalid,
        "legacy_v1": {"count": len(legacy), "files": legacy},
        "errors": errors,
        "latest_benchmark": latest_benchmark,
        "naming_rule": "research/data/snapshots/YYYY-MM-DD/HHMM_{KR_REGULAR|KR_CLOSE|US_CLOSE}.json",
        "schema_rule": "V3(schema_version='v3')는 필수 키·공식종가/NXT 분리·EW-50 벤치마크 엄격 검증; 2026-12 legacy_v1 은 고치지 않고 별도 분류",
    }


# ---------------------------------------------------------------------------
# 3-1) V3 레코드 구속 검증 (slot_id · EW-50 벤치마크)
def check_v3_records() -> dict:
    """V3 기간(2027-01-04~) 레코드가 공통 필드를 갖췄는지 검증.

    · 모든 V3 레코드: `slot_id` (예: 2027-01-04T09:00+09:00) 필수.
    · arm 로그(openai·local)의 status=='ok' 레코드: EW-50 벤치마크(ew50_return) 필수.
    · research_log(폴리)의 국내 정규장 계열 market 레코드: ew50_return(또는 benchmark.ew50_return) 필수.
    """
    start = parse_ts(V3_START_TS)
    out = {"ok": True, "v3_start_kst": V3_START_TS, "v3_records": 0, "records_by_file": {},
           "missing_slot_id": [], "missing_benchmark": []}
    for rel in TARGET_FILES:
        path = ROOT / rel
        if not path.exists():
            continue
        records, _, _ = read_jsonl(path)
        is_arm_log = ("openai" in rel) or ("local_llm" in rel)
        n_v3 = 0
        for idx, rec in enumerate(records):
            dt = parse_ts(rec.get("timestamp_kst") or rec.get("source_timestamp_kst"))
            if dt is None or dt < start:
                continue
            n_v3 += 1
            ts = rec.get("timestamp_kst") or rec.get("source_timestamp_kst")
            if not slot_utils.is_valid_slot_id(rec.get("slot_id")):
                out["missing_slot_id"].append({"file": rel, "record_index": idx,
                                                "timestamp_kst": ts, "slot_id": rec.get("slot_id")})
            if is_arm_log:
                needs_benchmark = str(rec.get("status") or "").lower() == "ok"
            else:
                market = str(rec.get("market") or "").upper()
                needs_benchmark = market in KR_BENCHMARK_MARKETS
            if needs_benchmark:
                bm = rec.get("benchmark") if isinstance(rec.get("benchmark"), dict) else {}
                val = rec.get("ew50_return", bm.get("ew50_return"))
                if not isinstance(val, (int, float)) or isinstance(val, bool):
                    out["missing_benchmark"].append({"file": rel, "record_index": idx, "timestamp_kst": ts,
                                                    "market": rec.get("market"), "ew50_return": val})
        out["records_by_file"][rel] = n_v3
        out["v3_records"] += n_v3
    out["missing_slot_id_count"] = len(out["missing_slot_id"])
    out["missing_benchmark_count"] = len(out["missing_benchmark"])
    out["ok"] = not out["missing_slot_id"] and not out["missing_benchmark"]
    return out


# ---------------------------------------------------------------------------
# 4) 매니페스트
# ---------------------------------------------------------------------------
def load_previous_manifest() -> dict | None:
    if not MANIFEST_PATH.exists():
        return None
    try:
        return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None


def previous_file_map(manifest: dict | None) -> dict:
    if not manifest:
        return {}
    out = {}
    for entry in manifest.get("files") or []:
        if isinstance(entry, dict) and entry.get("path"):
            out[entry["path"]] = entry
    return out


def build_manifest(now: datetime) -> dict:
    prev = load_previous_manifest()
    prev_files = previous_file_map(prev)

    files = [inspect_jsonl(p, prev_files) for p in TARGET_FILES]
    files.append(inspect_json_doc(UNIVERSE_PATH, prev_files))

    records = []
    if TARGET_FILES:
        records, _, _ = read_jsonl(ROOT / TARGET_FILES[0])
    track = recompute_1h(records)
    snapshots = inspect_snapshots()
    v3_records = check_v3_records()

    json_errors = sum(f.get("json_error_count", 0) for f in files if f["kind"] == "jsonl")
    json_errors += sum(1 for f in files if f["kind"] == "json" and f.get("json_error"))
    dup = sum(f.get("duplicate_count", 0) for f in files if f["kind"] == "jsonl")
    order = sum(len(f.get("order_violations") or []) for f in files if f["kind"] == "jsonl")
    missing = sum(len(f.get("missing_timestamps") or []) for f in files if f["kind"] == "jsonl")
    append_states = {
        f["path"]: (f.get("append_only") or {}).get("status")
        for f in files
        if f["kind"] == "jsonl"
    }
    append_violations = [p for p, s in append_states.items() if s == "rewritten"]

    checks = {
        "json_syntax": {"ok": json_errors == 0, "errors": json_errors},
        "timestamp_unique": {"ok": dup == 0, "duplicates": dup},
        "timestamp_monotonic": {"ok": order == 0, "violations": order},
        "timestamp_present": {"ok": missing == 0, "missing": missing},
        "append_only": {
            "status": "ok" if not append_violations else "violation",
            "states": append_states,
            "rewritten": append_violations,
        },
        "snapshots_valid": {"ok": not snapshots["errors"], "errors": len(snapshots["errors"]),
                            "v3_count": snapshots.get("v3_count", 0),
                            "v3_valid": snapshots.get("v3_valid_count", 0),
                            "legacy_v1_count": snapshots.get("legacy_v1_count", 0)},
        # V3 게이트(2026-12-19): 2027-01-04~ 레코드는 slot_id·EW-50 벤치마크가 없으면 FAIL
        "v3_record_conformance": {
            "ok": v3_records["ok"],
            "v3_records": v3_records["v3_records"],
            "missing_slot_id": v3_records["missing_slot_id_count"],
            "missing_benchmark": v3_records["missing_benchmark_count"],
        },
    }
    # overall_ok 버그 수정(2026-12-19): 스냅샷 스키마 FAIL 과 V3 레코드 미준수를
    # 종합(overall_ok)에서 빠뜨리지 않는다. (2026-12까지는 snapshots_valid FAIL 여도 True 였음)
    hard_ok = all(
        checks[k]["ok"]
        for k in ("json_syntax", "timestamp_unique", "timestamp_monotonic", "timestamp_present",
                  "snapshots_valid", "v3_record_conformance")
    )

    manifest = {
        "schema_version": SCHEMA_VERSION,
        "generated_at_kst": to_kst_iso(now),
        "generator": "research/verify_reproducibility.py",
        "git_head_at_generation": git_head(),
        "note": (
            "이 매니페스트는 검증 시점의 원자료 지문(SHA-256)과 재계산 성과를 고정한다. "
            "커밋 이력과 함께 읽어 사후 조작 여부를 입증한다. generated_at_kst는 매 실행마다 갱신된다."
        ),
        "overall_ok": hard_ok,
        "v3_gate": {"start_kst": V3_START_TS, "records": v3_records},
        "checks": checks,
        "files": files,
        "snapshots": snapshots,
        "track_recalculation": track,
        "previous_manifest": {
            "present": prev is not None,
            "generated_at_kst": (prev or {}).get("generated_at_kst"),
        },
    }
    return manifest


def write_manifest(manifest: dict) -> Path:
    MANIFEST_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = MANIFEST_PATH.with_suffix(".json.tmp")
    tmp.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    os.replace(tmp, MANIFEST_PATH)
    return MANIFEST_PATH


# ---------------------------------------------------------------------------
# 5) 콘솔 요약
# ---------------------------------------------------------------------------
def dwidth(text: str) -> int:
    """터미널 표시 폭(한글·전각 2칸)."""
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text)


def pad(text: str, width: int) -> str:
    return text + " " * max(0, width - dwidth(text))


def fmt_pct(value, digits=2):
    return "-" if value is None else f"{value:+.{digits}f}%"


def fmt_rate(hits, den, rate_pct):
    if not den:
        return "-"
    return f"{hits}/{den} ({rate_pct:.1f}%)"


def print_summary(manifest: dict) -> None:
    print("=" * 78)
    print(f"연구 로그 재현성·무결성 검증  ({manifest['generated_at_kst']})")
    print("=" * 78)

    print("\n[1] 파일 지문 및 문법 검사")
    print("  " + pad("path", 50) + pad("건수", 8) + pad("JSON", 7) + pad("중복", 7) + pad("단조", 7) + "sha256")
    for f in manifest["files"]:
        if f["kind"] != "jsonl":
            continue
        mono = "OK" if f["monotonic_increasing"] else "FAIL"
        sha = (f.get("sha256") or "-")[:12]
        print(
            "  " + pad(f["path"], 50) + pad(str(f["records"]), 8)
            + pad(str(f.get("json_error_count", 0)), 7)
            + pad(str(f.get("duplicate_count", 0)), 7)
            + pad(mono, 7) + sha
        )
    uni = next((f for f in manifest["files"] if f["kind"] == "json"), None)
    if uni:
        print(
            "  " + pad(uni["path"], 50) + pad(str(uni.get("universe_count", 0)), 8)
            + pad("OK" if uni.get("ok") else "FAIL", 7) + pad("-", 7) + pad("-", 7)
            + (uni.get("sha256") or "-")[:12]
        )

    print("\n[2] 추가 전용(Append-Only) 판정 — 이전 매니페스트 대비")
    prev_note = "이전 매니페스트 있음" if manifest["previous_manifest"]["present"] else "최초 기준선 생성"
    print(f"  ({prev_note}: {(manifest['previous_manifest']['generated_at_kst'] or '-')})")
    for f in manifest["files"]:
        if f["kind"] != "jsonl":
            continue
        ap = f.get("append_only") or {}
        print("  " + pad(f["path"], 50) + pad(ap.get("status", "-"), 18) + ap.get("detail", ""))

    snap = manifest["snapshots"]
    print(f"\n[3] 원시 시세 스냅샷: 총 {snap['count']}건 — V3 {snap.get('v3_valid_count', 0)}/{snap.get('v3_count', 0)} 통과, "
          f"legacy_v1 {snap.get('legacy_v1_count', 0)}건(2026-12 파일럿·보존)")
    if snap.get("errors"):
        for msg in snap["errors"][:10]:
            print(f"  ! {msg}")
    lb = snap.get("latest_benchmark")
    if lb:
        print(f"  최신 EW-50 벤치마크: slot={lb.get('slot_id')} ew50_return={lb.get('ew50_return')}% "
              f"kospi={lb.get('kospi_change_pct')}% kosdaq={lb.get('kosdaq_change_pct')}%")
    v3g = manifest.get("v3_gate") or {}
    if v3g:
        rec = v3g.get("records") or {}
        print(f"  V3 레코드 구속 검증({v3g.get('start_kst')}~): V3 레코드 {rec.get('v3_records', 0)}건 / "
              f"slot_id 누락 {rec.get('missing_slot_id_count', 0)} / EW-50 누락 {rec.get('missing_benchmark_count', 0)}")

    tr = manifest["track_recalculation"]
    print(f"\n[4] 1시간 뒤 검증 재계산 (단일 진실: {tr['source']})")
    print(f"  검증 블록 {tr['blocks_scanned']}개 / 1h 검증이 붙은 레코드 {tr['records_with_1h']}건"
          f" / Arm1(gpt·로컬) 블록 {tr['excluded_arm_blocks']}개는 Track A·B 집계에서 제외")
    labels = [("track_a", "Track A(전체 시장)"), ("track_b", "Track B(유니버스50)"),
              ("polly_ab", "A/B 공통(Polly 픽)")]
    print()
    print("  " + pad("구분", 22) + pad("회차", 6) + pad("종목", 6)
          + pad("방향 적중", 20) + pad("실수익(+0.2%)", 18) + "평균 등락")
    print("  " + "-" * 84)
    for key, name in labels:
        agg = tr["by_label"].get(key) or {}
        if not agg.get("items"):
            print("  " + pad(name, 22) + pad(str(agg.get("blocks", 0)), 6) + pad("0", 6) + "(검증 기록 없음)")
            continue
        print(
            "  " + pad(name, 22) + pad(str(agg["blocks"]), 6) + pad(str(agg["items"]), 6)
            + pad(fmt_rate(agg["direction_hits"], agg["direction_denominator"], agg["direction_rate_pct"]), 20)
            + pad(fmt_rate(agg["buy_net_hits"], agg["buy_items"], agg["buy_net_rate_pct"]), 18)
            + fmt_pct(agg["avg_return_pct"])
        )
    print()
    print("  " + pad("검증 구간", 22) + "Track A·B 라벨이 붙은 1시간 검증 블록의 기록 시각 범위")
    for key, name in labels:
        agg = tr["by_label"].get(key) or {}
        if not agg.get("first_timestamp_kst"):
            continue
        print("    " + pad(name, 32) + f"{agg['first_timestamp_kst']} ~ {agg['last_timestamp_kst']}")

    tb = tr["by_label"].get("track_b") or {}
    ab = tr["by_label"].get("polly_ab") or {}
    if tb.get("last_timestamp_kst") and ab.get("last_timestamp_kst") and tb["last_timestamp_kst"] < ab["last_timestamp_kst"]:
        print()
        print("  * Track B 단독 라벨 검증은 위 시각 이후 기록이 없다. 이후 회차는 "
              f"`universe_50_picks_matches_track_a`({tr['records_track_b_matches_a']}건)로 A와 픽이 동일해")
        print("    A/B 공통 행으로 집계되므로, Track B 성과는 아래 '유니버스50 소속' 교차 검증 행으로 이어서 산출한다.")

    print()
    print("  참고: 관망 방어 적중 / 관측 등락률 평균(관망을 0.00%로 처리한 포트폴리오 기준)")
    for key, name in labels:
        agg = tr["by_label"].get(key) or {}
        if not agg.get("items"):
            continue
        print(
            "    " + pad(name, 32)
            + pad("관망 " + fmt_rate(agg["hold_defense_hits"], agg["hold_items"], agg["hold_defense_rate_pct"]), 30)
            + f"포트폴리오 평균 {fmt_pct(agg['avg_return_portfolio_pct'])}"
        )

    bm = tr["by_membership"]
    if bm.get("universe_member", {}).get("items") or bm.get("off_universe", {}).get("items"):
        print("\n  교차 검증(라벨 무관, 티커 소속 기준)")
        for key, name in (("universe_member", "유니버스50 소속(=Track B 대상)"), ("off_universe", "유니버스 외(=Track A 전용)")):
            agg = bm.get(key) or {}
            if not agg.get("items"):
                continue
            print(
                "    " + pad(name, 32) + pad(f"{agg['items']}종목", 10)
                + pad("방향 " + fmt_rate(agg["direction_hits"], agg["direction_denominator"], agg["direction_rate_pct"]), 26)
                + pad("실수익 " + fmt_rate(agg["buy_net_hits"], agg["buy_items"], agg["buy_net_rate_pct"]), 24)
                + f"평균 {fmt_pct(agg['avg_return_pct'])}"
            )

    unresolved = sum(
        (tr["by_label"].get(k) or {}).get("unresolved_opinion_items", 0) for k in tr["by_label"]
    )
    if unresolved:
        print(f"\n  ! 의견을 확인하지 못한 종목 {unresolved}건은 방향 적중 분모에서 제외했다.")
    mism = tr["price_vs_logged_mismatch"]
    if mism:
        print(f"\n  ! 기준가·현재가 재계산과 기록된 등락률이 0.02%p 넘게 다른 항목 {len(mism)}건 "
              f"(가격 재계산값을 채택):")
        for m in mism[:5]:
            print(f"    - {m['record_timestamp_kst']} {m['ticker']}: 가격 {m['ret_from_prices']:+.2f} vs 기록 {m['ret_logged']:+.2f}")

    print("\n[5] 종합")
    for name, check in manifest["checks"].items():
        status = check.get("status") or ("OK" if check.get("ok") else "FAIL")
        detail = ""
        if name == "append_only" and check.get("rewritten"):
            detail = "  다시 쓰인 파일: " + ", ".join(check["rewritten"])
        print("  " + pad(name, 22) + str(status) + detail)
    print(f"  overall_ok = {manifest['overall_ok']}")
    print("=" * 78)


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------
def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="연구 로그 재현성·무결성 검증 및 SHA-256 매니페스트 생성"
    )
    parser.add_argument("--write-manifest", action="store_true", help="research/data/data_manifest.json 갱신")
    parser.add_argument("--strict", action="store_true", help="append-only 위반·스냅샷 오류도 실패(exit 1)로 처리")
    parser.add_argument("--json", action="store_true", help="요약을 JSON으로 출력(매니페스트 내용)")
    parser.add_argument("--quiet", action="store_true", help="요약 출력 생략")
    args = parser.parse_args(argv)

    now = kst_now()
    manifest = build_manifest(now)

    if args.write_manifest:
        path = write_manifest(manifest)
        if not args.quiet and not args.json:
            print(f"[manifest] {path.relative_to(ROOT).as_posix()} 갱신 완료 "
                  f"({manifest['generated_at_kst']})")
    if args.json:
        print(json.dumps(manifest, ensure_ascii=False, indent=2))
    elif not args.quiet:
        print_summary(manifest)

    exit_code = 0 if manifest["overall_ok"] else 1
    if args.strict:
        if manifest["checks"]["append_only"]["status"] != "ok":
            exit_code = 1
        if not manifest["checks"]["snapshots_valid"]["ok"]:
            exit_code = 1
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
