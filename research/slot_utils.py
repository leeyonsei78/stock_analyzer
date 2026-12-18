#!/usr/bin/env python3
"""V3 슬롯(slot) ID 유틸리티 — 실행 지터(jitter)가 있어도 같은 정시 라운드를 1:1 매칭한다.

배경 (work/stock_paper_q1/data_logic_gap_diagnosis.md C-1)
  - 2026년 12월 파일럿 구간의 실행 시각은 분(minute) 중앙값 1~2분, 최대 45~47분 지연이었고
    같은 시간대의 애드혹 실행(09:37·13:45·16:19 등)도 20건 섞여 있었다.
  - 분석 때마다 "그 시간대에서 가장 이른 실행을 정본으로" 고르는 사후 규칙을 쓰면 재현성이 약하다.
  - 그래서 V3부터는 모든 로그(openai_experiment·local_llm_replay·폴리 research_log)에
    **정시 라운드를 명시하는 `slot_id`** 를 공통 필드로 남긴다.

정의
  - `slot_id` = 실제 실행 시각(timestamp_kst)을 KST 기준 **그 시각이 속한 정시(hour)의 00분**으로
    내림한 값, ISO-8601 오프셋 포함. 예: 2026-12-19 09:03:27 KST → "2026-12-19T09:00+09:00".
  - `slot_minute_offset` = 실행 시각 - 슬롯 시작(분). 0~59.
  - `slot_status` = "canonical" (오프셋 <= 10분, 정시±10분) / "ad_hoc" (그 밖).
    → V3 본 분석은 `slot_id` 로만 매칭하고, `ad_hoc` 실행은 별도 표기한다(버리지 않는다).
  - `slot_type` (KR): 09~15시 "regular"(정규장 정시 라운드), 16시 "close"(마감 확인 라운드,
    패널 제외·공식 종가 확인용), 08시 "premarket", 그 외 "off_hours".
    미국(US)은 06시 "close", 22~05시 "regular", 그 외 "off_hours".

사용법
    from slot_utils import slot_info
    info = slot_info(datetime.now(KST), market="KR_REGULAR")
    # {"slot_id": "2026-12-19T09:00+09:00", "slot_hour": 9, "slot_minute_offset": 3,
    #  "slot_status": "canonical", "ad_hoc": False, "slot_type": "regular"}

표준 라이브러리만 사용한다.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Optional

KST = timezone(timedelta(hours=9))

# 정시로 인정하는 허용 오프셋(분). diagnosis C-1: "정시±10분 밖 실행은 ad_hoc: true"
SLOT_TOLERANCE_MIN = 10

SLOT_ID_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:00\+09:00$")

KR_REGULAR_HOURS = frozenset(range(9, 16))   # 09:00 ~ 15:00 KST
KR_PREMARKET_HOUR = 8
KR_CLOSE_HOUR = 16

US_REGULAR_HOURS = frozenset({22, 23, 0, 1, 2, 3, 4, 5})
US_CLOSE_HOUR = 6


def to_kst(dt: datetime) -> datetime:
    """aware/naive datetime을 KST aware로. naive는 KST로 간주한다."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=KST)
    return dt.astimezone(KST)


def parse_ts(value) -> Optional[datetime]:
    """ISO-8601 문자열/None → KST aware datetime. 해석 불가면 None."""
    if isinstance(value, datetime):
        return to_kst(value)
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return to_kst(dt)


def slot_start(dt: datetime) -> datetime:
    """dt가 속한 정시의 00분(KST, 초=0)."""
    k = to_kst(dt)
    return k.replace(minute=0, second=0, microsecond=0)


def slot_id(dt: datetime) -> str:
    """정시 슬롯 ID. 예: '2026-12-19T09:00+09:00'."""
    return slot_start(dt).isoformat(timespec="minutes")


def slot_minute_offset(dt: datetime) -> float:
    """실행 시각의 슬롯 내 위치(분). 0~59.999."""
    k = to_kst(dt)
    start = slot_start(dt)
    return (k - start).total_seconds() / 60.0


def is_canonical(dt: datetime, tolerance_min: float = SLOT_TOLERANCE_MIN) -> bool:
    return slot_minute_offset(dt) <= tolerance_min


def is_valid_slot_id(value) -> bool:
    return isinstance(value, str) and bool(SLOT_ID_RE.match(value))


def slot_type_for(dt: datetime, market: str | None = None) -> str:
    """슬롯 종류. market 문자열이 US로 시작하면 미국장 시간표를 쓴다."""
    hour = to_kst(dt).hour
    m = (market or "").upper()
    if m.startswith("US"):
        if hour == US_CLOSE_HOUR:
            return "close"
        return "regular" if hour in US_REGULAR_HOURS else "off_hours"
    if hour in KR_REGULAR_HOURS:
        return "regular"
    if hour == KR_CLOSE_HOUR:
        return "close"
    if hour == KR_PREMARKET_HOUR:
        return "premarket"
    return "off_hours"


def slot_info(dt: datetime, market: str | None = None,
              tolerance_min: float = SLOT_TOLERANCE_MIN) -> dict:
    """로그에 저장할 슬롯 메타데이터 묶음."""
    k = to_kst(dt)
    offset = slot_minute_offset(k)
    canonical = offset <= tolerance_min
    return {
        "slot_id": slot_id(k),
        "slot_hour": k.hour,
        "slot_minute_offset": int(round(offset)),
        "slot_status": "canonical" if canonical else "ad_hoc",
        "ad_hoc": not canonical,
        "slot_type": slot_type_for(k, market),
    }


def slot_fields(dt: datetime, market: str | None = None) -> dict:
    """레코드 최상위에 펼쳐 넣을 필드(공통 스키마)."""
    info = slot_info(dt, market)
    return {
        "slot_id": info["slot_id"],
        "slot_status": info["slot_status"],
        "slot_minute_offset": info["slot_minute_offset"],
        "slot_type": info["slot_type"],
        "ad_hoc": info["ad_hoc"],
    }


def next_hour_slot_id(value) -> Optional[str]:
    """slot_id(또는 timestamp)의 다음 정시 슬롯 ID."""
    dt = parse_ts(value)
    if dt is None:
        return None
    return slot_id(dt + timedelta(hours=1))


if __name__ == "__main__":  # pragma: no cover - 수동 확인용
    import sys

    target = parse_ts(sys.argv[1]) if len(sys.argv) > 1 else datetime.now(KST)
    print(slot_info(target, market=sys.argv[2] if len(sys.argv) > 2 else None))
