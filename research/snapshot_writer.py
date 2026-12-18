#!/usr/bin/env python3
"""V3 원시 시세 스냅샷 작성·검증기 (공식 종가 vs NXT 분리 + EW-50 벤치마크 동반).

배경 (work/stock_paper_q1/data_logic_gap_diagnosis.md B-3·B-4, C-2·C-3)
  - 2026년 12월 파일럿 스냅샷 19개 중 14개가 필수 키 누락으로 검증 실패했는데도
    `verify_reproducibility.py` 가 overall_ok=True 를 반환했다.
  - 16:00 마감 스냅샷의 `quotes` 는 NXT 시간외 시세여서 공식 종가와 최대 3.37% 달랐다
    (550개 관측 중 350개가 0.05% 초과). 채점에 NXT 가 섞이면 판정선(0%·+0.2%) 안쪽
    픽의 10% 안팎이 뒤집힌다.
  - 그래서 V3 스냅샷은 **KRX 정규장 공식 종가(`official_close`)와 NXT 시간외 시세(`nxt_price`)를
    분리 필드로 저장**하고, 채점 기준가는 `price_basis = "official_close"` 임을 명시한다.
  - 또한 매 스냅샷에 EW-50 동일가중 수익률(`benchmark.ew50_return`)과 지수 등락률을 함께 남긴다.

V3 스냅샷 스키마 (필수 키)
  schema_version "v3", snapshot_id, captured_at_kst, slot_id, slot_status,
  market, session, price_basis, source, indices, quotes, news, universe_sha256,
  prompt_version, benchmark{ew50_return, ew50_level, ew50_n, kospi_change_pct, ...}
  · market == "KR_CLOSE" (16:00 마감) 이면 추가로 official_close{}, nxt{} 와
    각 quote 의 official_close·nxt_price 키가 반드시 있어야 하고 price_basis=="official_close" 여야 한다.
  · `quotes[t].price` 는 항상 **채점 기준가**(KR_CLOSE 는 공식 종가)다.

2026년 12월 이전 형식(schema_version 없음)은 자동으로 `legacy_v1` 로 분류한다 — 고치지 않는다(프로토콜 §10.1).

사용법
  # 입력 JSON 으로 V3 스냅샷 생성
  python3 research/snapshot_writer.py --market KR_CLOSE \
      --input /tmp/snap_input.json \
      --out research/data/snapshots/2027-01-04/1600_KR_CLOSE.json
  # 기존 파일 검증(종류 판정 포함)
  python3 research/snapshot_writer.py --validate research/data/snapshots/2027-01-04/0900_KR_REGULAR.json

입력 JSON 예 (KR_CLOSE):
  {"indices": {"KOSPI": {"level": 5150.48, "change_pct": -0.06}, "KOSDAQ": {...}},
   "quotes": {"005930": {"name": "삼성전자", "price": 191100, "chg_pct": 1.24, "volume": 8123456}},
   "official_close": {"005930": 191100},
   "nxt": {"005930": 191400},
   "news": ["헤드라인1"]}

표준 라이브러리만 사용한다.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

RESEARCH_DIR = Path(__file__).resolve().parent
if str(RESEARCH_DIR) not in sys.path:
    sys.path.insert(0, str(RESEARCH_DIR))

import ew_benchmark  # noqa: E402
import slot_utils  # noqa: E402

SNAPSHOT_SCHEMA_VERSION = "v3"
UNIVERSE_PATH = RESEARCH_DIR / "universe_50.json"
PROMPT_VERSION = "v2-alpha-filter"

V3_REQUIRED_KEYS = (
    "schema_version", "snapshot_id", "captured_at_kst", "slot_id", "slot_status",
    "market", "session", "price_basis", "indices", "quotes", "news",
    "universe_sha256", "prompt_version", "benchmark",
)
VALID_SESSIONS = ("regular", "close", "premarket", "off_hours")
VALID_PRICE_BASIS = ("regular", "official_close")
CLOSE_SESSION_MARKETS = ("KR_CLOSE", "US_CLOSE")
CLOSE_MARKETS_REQUIRING_SEPARATION = ("KR_CLOSE",)   # 공식 종가 ↔ NXT 분리 필수

# 스냅샷 파일명 규칙(README): snapshots/YYYY-MM-DD/HHMM_{MARKET}.json
SNAPSHOT_NAME_RE = None  # verify_reproducibility 쪽 정규식과 동일(아래 main/validate에서 사용)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _is_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _is_hex64(v) -> bool:
    return isinstance(v, str) and len(v) == 64 and all(c in "0123456789abcdef" for c in v.lower())


def snapshot_kind(doc) -> str:
    """스냅샷 스키마 종류 판정 — 'v3' | 'legacy_v1'."""
    if isinstance(doc, dict):
        sv = str(doc.get("schema_version") or doc.get("data_version") or "").strip().lower()
        if sv in ("v3", "3", "3.0"):
            return "v3"
    return "legacy_v1"


def validate_v3_snapshot(doc: dict) -> list[str]:
    """V3 스냅샷 엄격 검증 — 오류 문자열 목록 반환(빈 리스트 = 통과)."""
    errors: list[str] = []
    if not isinstance(doc, dict):
        return ["최상위가 JSON 객체가 아님"]

    for k in V3_REQUIRED_KEYS:
        if k not in doc:
            errors.append(f"필수 키 누락: {k}")
    if doc.get("schema_version") != SNAPSHOT_SCHEMA_VERSION:
        errors.append(f"schema_version 이 '{SNAPSHOT_SCHEMA_VERSION}' 이어야 함(현재 {doc.get('schema_version')!r})")

    for k in ("snapshot_id", "market", "source", "prompt_version"):
        if not isinstance(doc.get(k), str) or not str(doc.get(k)).strip():
            errors.append(f"{k} 는 비어 있지 않은 문자열이어야 함")

    cap = slot_utils.parse_ts(doc.get("captured_at_kst"))
    if cap is None:
        errors.append("captured_at_kst 를 ISO-8601 시각으로 해석할 수 없음")
    if not slot_utils.is_valid_slot_id(doc.get("slot_id")):
        errors.append(f"slot_id 형식 오류: {doc.get('slot_id')!r} (예: 2027-01-04T09:00+09:00)")
    if doc.get("slot_status") not in ("canonical", "ad_hoc"):
        errors.append(f"slot_status 값 오류: {doc.get('slot_status')!r}")
    if doc.get("session") not in VALID_SESSIONS:
        errors.append(f"session 값 오류: {doc.get('session')!r}")
    if doc.get("price_basis") not in VALID_PRICE_BASIS:
        errors.append(f"price_basis 값 오류: {doc.get('price_basis')!r}")
    if not _is_hex64(doc.get("universe_sha256")):
        errors.append("universe_sha256 는 64자리 hex 여야 함")

    indices = doc.get("indices")
    if not isinstance(indices, dict) or not indices:
        errors.append("indices 는 비어 있지 않은 객체여야 함")

    quotes = doc.get("quotes")
    if not isinstance(quotes, dict) or not quotes:
        errors.append("quotes 는 비어 있지 않은 객체여야 함")
    else:
        for ticker, q in quotes.items():
            if not isinstance(q, dict):
                errors.append(f"quotes[{ticker}] 가 객체가 아님")
                continue
            price = q.get("price")
            if not _is_number(price) or price <= 0:
                errors.append(f"quotes[{ticker}].price 가 0보다 큰 숫자가 아님: {price!r}")
            if not isinstance(q.get("name", ""), str):
                errors.append(f"quotes[{ticker}].name 이 문자열이 아님")

    news = doc.get("news")
    if not isinstance(news, list):
        errors.append("news 는 배열이어야 함(없으면 빈 배열)")

    bm = doc.get("benchmark")
    if not isinstance(bm, dict):
        errors.append("benchmark 는 객체여야 함")
    else:
        if "ew50_return" not in bm:
            errors.append("benchmark.ew50_return 누락")
        elif bm.get("ew50_return") is not None and not _is_number(bm.get("ew50_return")):
            errors.append("benchmark.ew50_return 이 숫자가 아님")
        if not _is_number(bm.get("ew50_n")) or bm.get("ew50_n") < 1:
            errors.append("benchmark.ew50_n 이 1 이상의 숫자가 아님")
        if "kospi_change_pct" not in bm:
            errors.append("benchmark.kospi_change_pct 누락")
        market_str = str(doc.get("market") or "").upper()
        if market_str.startswith("KR") and bm.get("ew50_return") is None:
            errors.append("국내(KR) 스냅샷인데 benchmark.ew50_return 이 None 임")

    market_str = str(doc.get("market") or "").upper()
    if market_str in CLOSE_MARKETS_REQUIRING_SEPARATION:
        # 16:00 마감: 공식 종가 ↔ NXT 분리 필드 필수
        oc = doc.get("official_close")
        nxt = doc.get("nxt")
        if not isinstance(oc, dict) or not oc:
            errors.append("KR_CLOSE 스냅샷은 official_close 객체가 필요함")
        if not isinstance(nxt, dict) or not nxt:
            errors.append("KR_CLOSE 스냅샷은 nxt 객체가 필요함")
        if doc.get("price_basis") != "official_close":
            errors.append("KR_CLOSE 스냅샷의 price_basis 는 'official_close' 여야 함(NXT 를 기준가로 쓰지 않음)")
        if isinstance(quotes, dict):
            for ticker, q in quotes.items():
                if not isinstance(q, dict):
                    continue
                if "official_close" not in q:
                    errors.append(f"quotes[{ticker}].official_close 필드 누락")
                if "nxt_price" not in q:
                    errors.append(f"quotes[{ticker}].nxt_price 필드 누락")
    return errors


def validate_snapshot(doc) -> tuple[bool, list[str], str]:
    """(통과 여부, 오류 목록, 종류'v3'|'legacy_v1'). legacy_v1 은 오류로 세지 않는다."""
    kind = snapshot_kind(doc)
    if kind == "legacy_v1":
        return True, [], kind
    errors = validate_v3_snapshot(doc)
    return (not errors), errors, kind


def _num_or_none(v):
    if _is_number(v):
        return float(v)
    return None


def build_snapshot(
    *,
    market: str,
    indices: dict,
    quotes: dict,
    captured_at: Optional[datetime] = None,
    news: Optional[list] = None,
    official_close: Optional[dict] = None,
    nxt: Optional[dict] = None,
    source: str = "stock_analyzer V3 snapshot_writer",
    prompt_version: str = PROMPT_VERSION,
    universe: Optional[dict] = None,
    universe_sha256: Optional[str] = None,
    extra: Optional[dict] = None,
) -> dict:
    """V3 스냅샷 dict 생성(검증 포함 — 실패하면 ValueError)."""
    captured = slot_utils.to_kst(captured_at) if captured_at else datetime.now(slot_utils.KST)
    market_u = str(market).upper()
    info = slot_utils.slot_info(captured, market=market_u)

    quotes_out: dict = {}
    for ticker, q in (quotes or {}).items():
        if not isinstance(q, dict):
            continue
        item = dict(q)
        item.setdefault("name", "")
        quotes_out[str(ticker)] = item

    is_kr_close = market_u in CLOSE_MARKETS_REQUIRING_SEPARATION
    oc_map = dict(official_close or {})
    nxt_map = dict(nxt or {})

    if is_kr_close:
        missing_oc = [t for t in quotes_out if _num_or_none(oc_map.get(t)) is None]
        if missing_oc:
            raise ValueError(
                "KR_CLOSE 스냅샷인데 official_close(KRX 정규장 공식 종가)가 없는 종목: "
                + ", ".join(missing_oc[:10])
            )
        missing_nxt = [t for t in quotes_out if t not in nxt_map]
        if missing_nxt:
            raise ValueError("KR_CLOSE 스냅샷인데 nxt(NXT 시간외 시세)가 없는 종목: "
                             + ", ".join(missing_nxt[:10]))
        for ticker, item in quotes_out.items():
            oc = _num_or_none(oc_map.get(ticker))
            nxp = _num_or_none(nxt_map.get(ticker))
            item["official_close"] = oc
            item["nxt_price"] = nxp
            # 채점 기준가는 공식 종가. NXT 시세는 별도 필드에만 남긴다.
            item["price"] = oc
            if item.get("chg_pct") is None and item.get("change_pct") is not None:
                item["chg_pct"] = item.get("change_pct")
        price_basis = "official_close"
        session = "close"
    else:
        price_basis = "regular"
        session = info["slot_type"]

    bm = ew_benchmark.benchmark_block(quotes_out, indices, universe)

    if universe_sha256 is None:
        if UNIVERSE_PATH.exists():
            universe_sha256 = sha256_file(UNIVERSE_PATH)
        else:
            universe_sha256 = hashlib.sha256(b"").hexdigest()

    snap = {
        "schema_version": SNAPSHOT_SCHEMA_VERSION,
        "snapshot_id": f"{captured.replace(microsecond=0).isoformat()}_{market_u}",
        "captured_at_kst": captured.replace(microsecond=0).isoformat(),
        "slot_id": info["slot_id"],
        "slot_status": info["slot_status"],
        "slot_minute_offset": info["slot_minute_offset"],
        "market": market_u,
        "session": session,
        "price_basis": price_basis,
        "source": source,
        "indices": indices or {},
        "quotes": quotes_out,
        "news": list(news or []),
        "universe_sha256": universe_sha256,
        "prompt_version": prompt_version,
        "benchmark": bm,
    }
    if is_kr_close:
        snap["official_close"] = {t: _num_or_none(oc_map.get(t)) for t in quotes_out}
        snap["nxt"] = {t: _num_or_none(nxt_map.get(t)) for t in quotes_out}
    if extra:
        snap.update(extra)

    errors = validate_v3_snapshot(snap)
    if errors:
        raise ValueError("V3 스냅샷 검증 실패: " + "; ".join(errors[:10]))
    return snap


def load_universe() -> Optional[dict]:
    try:
        return json.loads(UNIVERSE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def write_snapshot(doc: dict, out_path: Path) -> Path:
    ok, errors, kind = validate_snapshot(doc)
    if kind != "v3" or not ok:
        raise ValueError("V3 스냅샷이 아니거나 검증 실패: " + "; ".join(errors[:10]))
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return out_path


def _default_out_path(captured: datetime, market: str) -> Path:
    k = slot_utils.to_kst(captured)
    day = k.strftime("%Y-%m-%d")
    hhmm = k.strftime("%H%M")
    return RESEARCH_DIR / "data" / "snapshots" / day / f"{hhmm}_{str(market).upper()}.json"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="V3 원시 시세 스냅샷 작성·검증")
    parser.add_argument("--market", help="예: KR_REGULAR, KR_CLOSE, US_CLOSE")
    parser.add_argument("--input", type=Path, help="스냅샷 재료 JSON (indices/quotes/official_close/nxt/news)")
    parser.add_argument("--out", type=Path, default=None, help="출력 경로(기본: 자동 파일명)")
    parser.add_argument("--captured-at", default=None, help="수집 시각 ISO-8601(기본: 지금 KST)")
    parser.add_argument("--source", default="stock_analyzer V3 snapshot_writer")
    parser.add_argument("--validate", type=Path, default=None, help="기존 스냅샷 파일 검증")
    args = parser.parse_args(argv)

    if args.validate:
        doc = json.loads(args.validate.read_text(encoding="utf-8"))
        ok, errors, kind = validate_snapshot(doc)
        print(f"{args.validate}: kind={kind} ok={ok}")
        for e in errors:
            print("  !", e)
        return 0 if ok else 1

    if not args.market or not args.input:
        parser.error("--market 과 --input 이 필요합니다(또는 --validate).")

    payload = json.loads(args.input.read_text(encoding="utf-8"))
    captured = slot_utils.parse_ts(args.captured_at) if args.captured_at else None
    snap = build_snapshot(
        market=args.market,
        indices=payload.get("indices") or {},
        quotes=payload.get("quotes") or {},
        captured_at=captured,
        news=payload.get("news") or [],
        official_close=payload.get("official_close"),
        nxt=payload.get("nxt"),
        source=args.source,
        universe=load_universe(),
        extra=payload.get("extra"),
    )
    out = args.out or _default_out_path(slot_utils.parse_ts(snap["captured_at_kst"]), args.market)
    write_snapshot(snap, out)
    bm = snap["benchmark"]
    print(f"[snapshot] {out}  slot_id={snap['slot_id']}  ew50_return={bm.get('ew50_return')} "
          f"kospi={bm.get('kospi_change_pct')}  price_basis={snap['price_basis']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
