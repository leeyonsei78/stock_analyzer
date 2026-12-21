#!/usr/bin/env python3
"""장중 외국인·기관 추정가집계(잠정 수급) 수집 — 연구 실험 공통 입력 (2026-12-12 추가).

무엇을 하는가
  고정 유니버스 50종목에 대해 한국투자증권 실계좌 Open API의 TR `HHPTJ04160200`
  (종목별 외인·기관 추정가집계)를 호출해 **오늘 장중 잠정 순매수 수량**을 모은다.

왜 필요한가 (논문 관점)
  - `stock-monitor`(전통 퀀트)와 `gpt-5.4-mini`·로컬 LLM이 **같은 정보 조건**에서 비교되어야 한다.
    2026-12-12 실계좌 전환과 함께 퀀트에는 장중 가집계가 들어가므로, LLM 프롬프트에도 같은 값을
    넣어야 4파전 비교의 입력 패리티가 유지된다(사용자 합의: 안 B).
  - 이 TR은 증권사 직원이 장중에 집계/입력한 잠정치이며, 입력 시각은 외국인 09:30/11:20/13:20/14:30,
    기관 10:00/11:20/13:20/14:30 (사정에 따라 변동). 확정치가 아니므로 프롬프트·로그에서
    반드시 `가집계`로 표기하고, `supply_source="provisional"` 메타데이터를 남긴다.

설계 원칙
  - **표준 라이브러리만** 사용(urllib) — 이 저장소의 실험 스크립트는 GitHub Actions에서 pip install 없이 돈다.
  - **실패해도 실험은 계속**: 키가 없거나, 장외/주말이거나, API가 거부하면 `available=False`와 사유를
    돌려주고 프롬프트에는 "미제공" 한 줄만 남긴다(기존 동작 보존, 재현성 해시도 안정적).
  - **토큰 낭비 방지**: KIS 접근토큰은 유효 24시간이고 1분당 1회만 발급된다(6시간 내 재요청은 같은 값).
    로컬 실행은 `research/data/.kis_token_cache.json`(git 미추적)에, GitHub Actions는
    `KIS_ACCESS_TOKEN`/`SUPABASE_*`가 있을 때 그 캐시를 재사용한다. 없으면 1회 발급하고,
    EGW00133(발급 과다)이면 65초 뒤 1회만 재시도한다.
  - 이 모듈은 **읽기 전용 조회만** 한다(주문 API 호출 없음).

환경변수
  KIS_APP_KEY, KIS_APP_SECRET   실계좌 AppKey/AppSecret (없으면 available=False)
  KIS_BASE_URL                  기본 https://openapi.koreainvestment.com:9443 (테스트에서 오버라이드)
  KIS_ACCESS_TOKEN              (선택) 이미 발급된 토큰이 있으면 발급 생략
  SUPABASE_URL, SUPABASE_KEY    (선택) stock-monitor와 같은 토큰 캐시 테이블 재사용

사용 예
  from supply_kis import fetch_provisional_supply
  supply = fetch_provisional_supply([{"ticker": "005930"}, ...])
  supply["available"], supply["stocks"]["005930"]  # → True, {"foreign": 12000, ...}
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable, Optional

# ---------------------------------------------------------------- 상수
TR_ID = "HHPTJ04160200"
PATH_ESTIMATE = "/uapi/domestic-stock/v1/quotations/investor-trend-estimate"
DEFAULT_BASE_URL = "https://openapi.koreainvestment.com:9443"
# 입력구분 코드 → 입력 시각 라벨 (KIS 공식 문서·예제 기준)
SLOTS = {"1": "09:30", "2": "10:00", "3": "11:20", "4": "13:20", "5": "14:30"}
# 가집계가 존재할 수 있는 시간대(KST): 장 시작 직후 첫 입력(외국인 09:30) 전에는 비어 있다.
WINDOW_START_MIN = 9 * 60 + 40      # 09:40 — 첫 입력(외국인 09:30) + 지연 여유
WINDOW_END_MIN = 15 * 60 + 31       # 15:31
TOKEN_CACHE_PATH = Path(__file__).resolve().parent / "data" / ".kis_token_cache.json"
REQUEST_TIMEOUT = 10.0
SLEEP_BETWEEN_CALLS = 0.06          # 초당 호출 한도(실전 20/s) 여유
MAX_TICKERS = 60                    # 방어적 상한(고정 유니버스 50 + 여유)


# ---------------------------------------------------------------- 시간 유틸
def kst_now() -> datetime:
    try:
        from zoneinfo import ZoneInfo

        return datetime.now(ZoneInfo("Asia/Seoul"))
    except Exception:  # tzdata 없는 환경
        return datetime.now(timezone(timedelta(hours=9)))


def in_provisional_window(now: Optional[datetime] = None) -> bool:
    """KST 평일 **09:40~15:31** 인지 (주말·심야에는 호출하지 않는다).

    ⚠️ 2026-12-12 실측: 휴장일(토요일)에도 HHPTJ04160200 이 **직전 거래일 입력 5구간을 그대로**
    돌려줬다. 첫 입력시각(외국인 09:30) + 입력 지연 여유(±10분)를 둔 09:40 이전에는 호출하지
    않는다 — 개장 직전에 부르면 전일 가집계를 오늘 잠정치로 오인할 수 있다.
    """
    now = now or kst_now()
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone(timedelta(hours=9)))
    local = now.astimezone(timezone(timedelta(hours=9)))
    if local.weekday() >= 5:
        return False
    minutes = local.hour * 60 + local.minute
    return WINDOW_START_MIN <= minutes <= WINDOW_END_MIN


# 가집계 입력시각(외국인 09:30·기관 10:00, 이후 11:20/13:20/14:30) + 지연 ±10분 여유
_SCHEDULE = ((9 * 60 + 40, 1), (10 * 60 + 10, 2), (11 * 60 + 30, 3), (13 * 60 + 30, 4), (14 * 60 + 40, 5))


def expected_slot(now: Optional[datetime] = None) -> int:
    """지금 시각에 존재할 수 있는 가장 늦은 입력구분(1~5). 이보다 늦은 구간이 오면 전일 값으로 본다."""
    now = now or kst_now()
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone(timedelta(hours=9)))
    local = now.astimezone(timezone(timedelta(hours=9)))
    minutes = local.hour * 60 + local.minute
    expected = 0
    for at, slot in _SCHEDULE:
        if minutes >= at:
            expected = slot
    return expected


# ---------------------------------------------------------------- HTTP
def _post_json(url: str, payload: dict, timeout: float) -> tuple[int, dict]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url, data=body, method="POST",
        headers={"content-type": "application/json; charset=utf-8"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(raw)
        except Exception:  # noqa: BLE001
            return e.code, {"error": raw[:400]}
    except Exception as e:  # noqa: BLE001
        return 0, {"error": f"{type(e).__name__}: {e}"}


def _get_json(url: str, headers: dict, params: dict, timeout: float) -> tuple[int, dict]:
    full = url + ("?" + urllib.parse.urlencode(params) if params else "")
    req = urllib.request.Request(full, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(raw)
        except Exception:  # noqa: BLE001
            return e.code, {"error": raw[:400]}
    except Exception as e:  # noqa: BLE001
        return 0, {"error": f"{type(e).__name__}: {e}"}


# ---------------------------------------------------------------- 토큰
def _read_local_cache() -> Optional[str]:
    try:
        doc = json.loads(TOKEN_CACHE_PATH.read_text(encoding="utf-8"))
        if doc.get("expires", "") > kst_now().strftime("%Y-%m-%d %H:%M:%S"):
            return doc.get("token")
    except Exception:  # noqa: BLE001 - 캐시 없음/깨짐은 무시
        return None
    return None


def _write_local_cache(token: str, expires: str) -> None:
    try:
        TOKEN_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        TOKEN_CACHE_PATH.write_text(
            json.dumps({"token": token, "expires": expires}, ensure_ascii=False), encoding="utf-8"
        )
        os.chmod(TOKEN_CACHE_PATH, 0o600)
    except Exception:  # noqa: BLE001 - 캐시 실패는 치명적이지 않다
        pass


def _supabase_token() -> Optional[str]:
    """stock-monitor와 같은 Supabase 토큰 캐시 재사용.

    2026-12-21 수정 — 이 조회가 실패하면 아래 get_token()이 **매 실행마다 새 토큰을 발급**한다
    (KIS 알림톡 발송). 그런데 실패 원인이 조용히 묻혀(return None) 원인을 알 수 없었으므로,
    이제는 사유를 한 줄 찍는다. GitHub Actions 로그에서 이 줄이 보이면 stock_analyzer 저장소
    Secrets 에 SUPABASE_URL·SUPABASE_KEY 가 비어 있다는 뜻이다.
    """
    url, key = os.getenv("SUPABASE_URL"), os.getenv("SUPABASE_KEY")
    if not url or not key:
        print(
            "[warn] SUPABASE_URL/SUPABASE_KEY 미설정 — Supabase 토큰 캐시를 건너뜁니다 "
            "(매 실행 새 KIS 토큰 발급 원인)"
        )
        return None
    try:
        req = urllib.request.Request(
            f"{url.rstrip('/')}/rest/v1/stock_kis_token_cache?select=access_token,expires_at",
            headers={"apikey": key, "Authorization": f"Bearer {key}", "Accept": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            rows = json.loads(resp.read().decode("utf-8"))
        if not rows:
            return None
        raw = str(rows[0].get("access_token") or "")
        expires_at = str(rows[0].get("expires_at") or "")
        if expires_at and _is_expired(expires_at):
            return None
        env, token = None, raw
        if ":" in raw:
            head, _, rest = raw.partition(":")
            if head in ("mock", "real"):
                env, token = head, rest
        if env == "mock":      # 모의투자 토큰은 실전 도메인에서 쓸 수 없다
            return None
        return token or None
    except Exception as e:  # noqa: BLE001
        print(f"[warn] Supabase 토큰 캐시 조회 실패 — 새로 발급합니다: {type(e).__name__}: {e}")
        return None


def _is_expired(expires_at: str) -> bool:
    """expires_at 문자열이 이미 지났는지. ISO(+00:00) 파싱을 우선하고, 실패하면 문자열 비교."""
    try:
        dt = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt <= datetime.now(timezone.utc)
    except Exception:  # noqa: BLE001
        return expires_at <= datetime.now(timezone.utc).isoformat()


def _save_supabase_token(token: str, expires_at_utc: str) -> bool:
    """이 모듈이 새로 발급한 토큰을 stock-monitor와 공유하는 Supabase 캐시에 저장한다.

    stock-monitor의 `save_access_token()`과 같은 테이블·형식(id=1, `real:` 접두어)을 쓴다.
    이렇게 해야 supply_kis가 먼저 발급한 날에도 이후 실행과 stock-monitor가 그 토큰을 재사용한다.
    """
    url, key = os.getenv("SUPABASE_URL"), os.getenv("SUPABASE_KEY")
    if not url or not key:
        return False
    payload = [{"id": 1, "access_token": f"real:{token}", "expires_at": expires_at_utc}]
    req = urllib.request.Request(
        f"{url.rstrip('/')}/rest/v1/stock_kis_token_cache",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers={
            "apikey": key,
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "Prefer": "resolution=merge-duplicates,return=minimal",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            return 200 <= resp.status < 300
    except Exception as e:  # noqa: BLE001
        print(f"[warn] Supabase 토큰 캐시 저장 실패: {type(e).__name__}: {e}")
        return False


def get_token(base_url: str, timeout: float = REQUEST_TIMEOUT) -> tuple[Optional[str], str]:
    """(token, source) — source는 env|cache|supabase|issued|none, 실패 시 error 문자열은 별도 확인."""
    env_token = (os.getenv("KIS_ACCESS_TOKEN") or "").strip()
    if env_token:
        return env_token, "env"
    app_key = (os.getenv("KIS_APP_KEY") or "").strip()
    app_secret = (os.getenv("KIS_APP_SECRET") or "").strip()
    if not app_key or not app_secret:
        return None, "no_credentials"

    cached = _read_local_cache()
    if cached:
        return cached, "cache"
    sb = _supabase_token()
    if sb:
        _write_local_cache(sb, (kst_now() + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S"))
        return sb, "supabase"

    payload = {"grant_type": "client_credentials", "appkey": app_key, "appsecret": app_secret}
    for attempt in range(2):
        status, body = _post_json(f"{base_url}/oauth2/tokenP", payload, timeout)
        if status == 200 and body.get("access_token"):
            expires = body.get("access_token_token_expired") or (
                kst_now() + timedelta(hours=23)
            ).strftime("%Y-%m-%d %H:%M:%S")
            _write_local_cache(body["access_token"], expires)
            # 2026-12-21: 발급한 토큰을 Supabase 캐시에도 저장해 다음 실행·stock-monitor가 재사용
            # (아침 1회 발급으로 끝나게 — 매시간 발급/알림톡 반복 방지)
            _save_supabase_token(
                body["access_token"],
                (kst_now() + timedelta(hours=23)).astimezone(timezone.utc).isoformat(),
            )
            return body["access_token"], "issued"
        code = str(body.get("error_code") or body.get("msg_cd") or "")
        msg = str(body.get("error_description") or body.get("msg1") or body.get("error") or "")[:200]
        # EGW00133: 토큰 발급 요청 과다(1분당 1회) — 65초 뒤 1회만 재시도
        if attempt == 0 and (status == 403 or "EGW00133" in code or "1분" in msg):
            time.sleep(65)
            continue
        print(f"[warn] KIS 토큰 발급 실패(status={status}, code={code}): {msg}")
        break
    return None, "none"


# ---------------------------------------------------------------- 가집계 조회
def _parse_rows(rows: Iterable[dict]) -> tuple[dict, int]:
    """output2에서 가장 늦은 입력구분 행을 뽑아 (값 dict, 입력구분 번호) 반환."""
    best_row, best_slot = None, 0
    for row in rows or []:
        try:
            slot = int(str(row.get("bsop_hour_gb") or "0"))
        except ValueError:
            slot = 0
        if best_row is None or slot > best_slot:
            best_row, best_slot = row, slot
    if best_row is None:
        return {}, 0

    def _num(key: str) -> int:
        raw = best_row.get(key)
        if raw in (None, ""):
            return 0
        text = str(raw).strip().replace(",", "")
        try:
            return int(text)          # KIS는 "-00000000003641000"처럼 0으로 채워 보낸다 — int가 정확
        except ValueError:
            try:
                return int(float(text))
            except ValueError:
                return 0

    return {
        "foreign": _num("frgn_fake_ntby_qty"),
        "institution": _num("orgn_fake_ntby_qty"),
        "sum": _num("sum_fake_ntby_qty"),
    }, best_slot


def fetch_provisional_supply(
    stocks: Iterable[dict],
    now: Optional[datetime] = None,
    base_url: Optional[str] = None,
    timeout: float = REQUEST_TIMEOUT,
    force: bool = False,
) -> dict:
    """고정 유니버스 종목들의 장중 외인·기관 가집계를 수집한다.

    반환:
      available          : bool — 1종목이라도 유효한 가집계를 받았는지
      reason             : 사용 불가 사유 (available=True면 None)
      stocks             : {ticker: {"foreign": int, "institution": int, "sum": int}}
      coverage / total   : 값이 채워진 종목 수 / 요청 종목 수
      slot               : 대표 입력시각 라벨(가장 많이 나온 값) — 예 "13:20"
      fetched_at_kst     : 수집 시각(ISO, KST)
      token_source       : env|cache|supabase|issued|none
      errors             : [{ticker, error}, ...] (최대 5건만 보관)
    """
    now = now or kst_now()
    base = (base_url or os.getenv("KIS_BASE_URL") or DEFAULT_BASE_URL).rstrip("/")
    codes = [str(s.get("ticker") or "").strip() for s in stocks]
    codes = [c for c in codes if c][:MAX_TICKERS]
    out = {
        "available": False,
        "reason": None,
        "stocks": {},
        "coverage": 0,
        "total": len(codes),
        "slot": "",
        "fetched_at_kst": now.isoformat(timespec="seconds"),
        "token_source": "none",
        "errors": [],
    }
    if not codes:
        out["reason"] = "no_tickers"
        return out
    if not force and not in_provisional_window(now):
        out["reason"] = "outside_market_hours (평일 09:40~15:31 KST 밖 — 주말/장외)"
        return out

    token, source = get_token(base, timeout=timeout)
    out["token_source"] = source
    if not token:
        out["reason"] = f"token_unavailable ({source})"
        return out

    headers = {
        "content-type": "application/json",
        "authorization": f"Bearer {token}",
        "appkey": (os.getenv("KIS_APP_KEY") or ""),
        "appsecret": (os.getenv("KIS_APP_SECRET") or ""),
        "tr_id": TR_ID,
        "custtype": "P",
    }
    slot_counts: dict[str, int] = {}
    expected = expected_slot(now)
    stale_skipped = 0
    for code in codes:
        status, body = _get_json(
            base + PATH_ESTIMATE, headers, {"MKSC_SHRN_ISCD": code}, timeout
        )
        if status != 200 or str(body.get("rt_cd", "0")) != "0":
            msg = str(body.get("msg1") or body.get("error") or f"HTTP {status}")[:160]
            if len(out["errors"]) < 5:
                out["errors"].append({"ticker": code, "error": msg})
            # 토큰 만료/거부(401)면 남은 종목을 계속 두드리지 않는다
            if status in (401, 403):
                out["reason"] = f"auth_rejected (HTTP {status}: {msg})"
                break
            continue
        values, slot = _parse_rows(body.get("output2") or [])
        if not values:
            continue
        # 지금 시각에 있을 수 없는 입력구간이면 전일 데이터로 보고 버린다
        if slot > expected + 1:
            stale_skipped += 1
            continue
        out["stocks"][code] = values
        label = SLOTS.get(str(slot), str(slot))
        slot_counts[label] = slot_counts.get(label, 0) + 1
        time.sleep(SLEEP_BETWEEN_CALLS)

    if stale_skipped:
        out["stale_session_skipped"] = stale_skipped

    out["coverage"] = len(out["stocks"])
    out["available"] = out["coverage"] > 0
    if out["available"]:
        out["slot"] = max(slot_counts, key=slot_counts.get)
        out["reason"] = None
    elif out["reason"] is None:
        out["reason"] = (
            f"stale_previous_session (모든 종목의 입력구분이 현재 시각 기대치({expected})보다 늦음 — "
            f"직전 거래일 데이터)"
            if stale_skipped
            else "empty_output2 (장 시작 직후·입력 전·휴장일 가능)"
        )
    return out


if __name__ == "__main__":  # 간단 수동 점검: python research/supply_kis.py 005930 000660
    import sys

    tickers = sys.argv[1:] or ["005930"]
    res = fetch_provisional_supply([{"ticker": t} for t in tickers])
    print(json.dumps(res, ensure_ascii=False, indent=2))
