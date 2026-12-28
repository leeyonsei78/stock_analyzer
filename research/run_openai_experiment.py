#!/usr/bin/env python3
"""고정 API 실험 트랙(Treatment 1: LLM-Fixed-API, model=gpt-5.4-mini) 1회 실행 스크립트.

무엇을 하는가
  1) `universe_50.json`(Track B 고정 50종목)과 KOSPI/KOSDAQ 지수를 네이버 증권 API로 수집
  2) 장중 외국인·기관 **추정가집계**(KIS 실계좌 TR HHPTJ04160200, 잠정치)를 같은 50종목에 대해 수집
     — `stock-monitor`(전통 퀀트)와 **동일한 정보 조건**을 맞추기 위함(2026-12-12, 사용자 합의 "안 B")
  3) 네이버 종목 뉴스 + RSS(한국경제 증권/연합뉴스 경제)에서 당일 증시 헤드라인 수집
  4) `prompts/v2-alpha-filter.md`(동결 규칙)를 그대로 포함한 고정 프롬프트 조립
  5) OpenAI Chat Completions(`model="gpt-5.4-mini"`, `response_format={"type": "json_object"}`) 1회 호출
  6) 응답 원문·파라미터·입력 요약을 `data/openai_gpt54mini_log.jsonl`에 1줄 append

재현성 원칙
  - 모델 ID(`MODEL_ID`)·temperature(0.0)·seed(42)·프롬프트는 코드/파일에 고정되어 있고 CLI로 바꿀 수 없다.
    (동결 기간 중 파라미터 변경 금지 — 바꾸려면 새 ablation arm 으로 분리한다.)
  - 결정론적 리플레이(deterministic replay)용으로 실제 전송한 system/user 프롬프트 **전문**과 응답 원문·토큰
    사용량을 로그에 그대로 남긴다. 같은 입력 스냅샷을 다시 주입하면 같은 결과를 재현·검증할 수 있다.
  - 실행마다 프롬프트 원문 SHA-256, 규칙 스냅샷 SHA-256, 유니버스 SHA-256, 실제 전송 payload를 로그에 남긴다.
  - API 호출 실패·검증 실패도 status="error" 레코드로 남겨 시계열에서 실행 자체를 감사할 수 있게 한다.

사용법
  python research/run_openai_experiment.py --dry-run          # 키 없이 수집+프롬프트 조립만 (API 호출 없음)
  python research/run_openai_experiment.py --dry-run --print-prompt
  OPENAI_API_KEY=sk-... python research/run_openai_experiment.py
  python research/run_openai_experiment.py --fixture tests/fixtures/market_snapshot_sample.json
  python research/run_openai_experiment.py --log-path /tmp/log.jsonl --fixture ...
  python research/run_openai_experiment.py --no-supply         # Arm 1-NoSupply: 수급 블록을 통째로 뺀 ablation
  python research/run_openai_experiment.py --force-supply --dry-run   # 장외에도 가집계 조회 점검

동결 스냅샷 · 짝지음 ablation (2026-12-28 추가)
  · `--save-snapshot <path>`: 이 실행에서 수집한 그대로의 시장 스냅샷(quotes·indices·supply·news·
    슬롯 메타·captured_at_kst·universe_sha256·snapshot_sha256)을 JSON 으로 저장한다.
  · `--snapshot-file <path>`: 라이브 수집을 건너뛰고 그 스냅샷을 그대로 불러온다(다시 쓰지 않는다).
    같은 스냅샷을 Arm 1(news+supply)·Arm 1-NoNews(`--no-news`)·Arm 1-NoSupply(`--no-supply`)가
    공유하므로 시세·지수·시각(as_of)·수급이 바이트 동일하다(파일럿의 39~97초 시세 드리프트 제거).
    로그 레코드에 `snapshot_sha256`(본문 정규화 JSON 의 SHA-256)과 `reused_snapshot=true/false` 가 남는다.
  · `--no-supply` 는 수급 가집계 섹션을 사용자 프롬프트에서 통째로 빼고(시스템 프롬프트의 수급 문구·
    마무리 문장의 수급 언급도 뺀다 — 2026-12-12 이전 V1 템플릿과 바이트 동일), 로그 문맥에서도 제거한다.
    레코드에 `supply_ablated=true` · `no_supply=true` 가 남고, 별도 로그
    `research/data/openai_gpt54mini_nosupply_log.jsonl` · 별도 arm ID(`T1-NoSupply-Fixed-API`)로 기록된다.
  · 세 arm 은 기본 로그 경로가 서로 다르다: openai_gpt54mini_log.jsonl /
    openai_gpt54mini_nonews_log.jsonl / openai_gpt54mini_nosupply_log.jsonl.
  python research/run_openai_experiment.py --dry-run --save-snapshot /tmp/snap.json
  python research/run_openai_experiment.py --dry-run --no-news    --snapshot-file /tmp/snap.json
  python research/run_openai_experiment.py --dry-run --no-supply  --snapshot-file /tmp/snap.json

수급 가집계 입력 (2026-12-12 추가)
  · 장중(평일 09:40~15:31 KST)에만 실제 조회한다. 주말/장외/키없음/API실패는 `available=False`로
    내려가고 프롬프트에는 "가집계 미제공" 한 줄이 들어간다 — 실험은 중단되지 않는다.
  · 환경변수: KIS_APP_KEY / KIS_APP_SECRET (GitHub Secrets). 토큰은 24시간 유효·1분당 1회 발급이라
    로컬은 `research/data/.kis_token_cache.json`(git 미추적)에, CI는 가능하면 재사용한다.
  · 로그에 `experiment_phase`(v1_confirmed_only / v2_provisional_supply), `supply_data_included`,
    `supply_coverage`, `supply_slot`, `supply`(종목별 가집계) 필드가 남아 V1/V2 표본을 바로 나눌 수 있다.
  · `--no-news`(순수 수치 조건)에도 가집계는 수치 데이터라 포함한다. 가집계까지 빼려면 `--no-supply`를 준다.
  · 가집계가 없을 때(장외·조회 실패·스냅샷에 없음)는 프롬프트에 "가집계 미제공" 한 줄만 들어간다.
    `--no-supply` 는 이와 다르다: 수급 섹션 자체가 프롬프트에서 사라진다(Arm 1-NoSupply).

종료 코드
  0  정상(dry-run 포함) — 로그 append 또는 preview 저장 완료
  1  실패 — 키 없음(비 dry-run), 수집 실패, API 오류, 응답 검증 실패
  2  사용법/입력 파일 오류

외부 패키지 의존 없음(Python 3.9+ 표준 라이브러리만 사용). GitHub Actions에서 pip install 없이 실행된다.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import random
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

# 장중 외인·기관 가집계 수집 모듈(같은 폴더) — 표준 라이브러리만 사용
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import supply_kis  # noqa: E402
# V3 공통 필드 유틸리티 (2026-12-19): 정시 슬롯 ID · EW-50 벤치마크
import ew_benchmark  # noqa: E402
import slot_utils  # noqa: E402

# ---------------------------------------------------------------- 고정 상수 (동결)
MODEL_ID = "gpt-5.4-mini"          # Treatment 1 모델 ID — 변경 금지(동결)
TEMPERATURE = 0.0                  # 결정론 고정 — 변경 금지(동결)
SEED = 42                          # 결정론 고정(지원 시 전송, 미지원이면 로그에 명시하고 생략)
MAX_OUTPUT_TOKENS = 2000
PROMPT_VERSION = "v2-alpha-filter"
# 프롬프트 **템플릿**(궁금증: 규칙 파일 v2-alpha-filter.md 는 동결 유지) 버전 — 2026-12-12
# 장중 수급 가집계 섹션을 추가하며 올렸다. V1(12/01~12/12, 가집계 없음)과 V2(12/14~)의 기록을
# 사후에 구분하기 위한 식별자이며, 규칙 스냅샷 자체는 바꾸지 않았다(공정성 유지).
PROMPT_TEMPLATE_VERSION = "v2.1-provisional-supply"
# 장중 수급 가집계가 입력 조건에 포함되는 첫 실험 구간(V2) — stock-monitor의 V2와 동일 경계
SUPPLY_FEATURE_START = date(2026, 12, 14)
PHASE_V1 = "v1_confirmed_only"
PHASE_V2 = "v2_provisional_supply"
EXPERIMENT_ARM = "T1-LLM-Fixed-API"
TRACK = "B-Fixed50"
TOP_N = 5
MAX_NEWS = 30
DEFAULT_BASE_URL = "https://api.openai.com/v1"
LOG_SCHEMA = "openai_fixed_experiment/1"

RESEARCH_DIR = Path(__file__).resolve().parent
UNIVERSE_PATH = RESEARCH_DIR / "universe_50.json"
RULES_PATH = RESEARCH_DIR / "prompts" / f"{PROMPT_VERSION}.md"
DEFAULT_LOG_PATH = RESEARCH_DIR / "data" / "openai_gpt54mini_log.jsonl"
DEFAULT_PREVIEW_PATH = RESEARCH_DIR / "data" / "dry_run" / "last_payload.json"

ARM_NONEWS = "T1-NoNews-Fixed-API"
DEFAULT_NONEWS_LOG_PATH = RESEARCH_DIR / "data" / "openai_gpt54mini_nonews_log.jsonl"
DEFAULT_NONEWS_PREVIEW_PATH = RESEARCH_DIR / "data" / "dry_run" / "last_payload_nonews.json"

# Arm 1-NoSupply (2026-12-28): Arm 1 과 같은 스냅샷에서 수급 블록만 제거한 짝지음 ablation
ARM_NOSUPPLY = "T1-NoSupply-Fixed-API"
DEFAULT_NOSUPPLY_LOG_PATH = RESEARCH_DIR / "data" / "openai_gpt54mini_nosupply_log.jsonl"
DEFAULT_NOSUPPLY_PREVIEW_PATH = RESEARCH_DIR / "data" / "dry_run" / "last_payload_nosupply.json"

# --no-news 와 --no-supply 를 함께 준 경우(참고용 조합 — V3-Baseline arm 은 아님)
ARM_NONEWS_NOSUPPLY = "T1-NoNews-NoSupply-Fixed-API"
DEFAULT_NONEWS_NOSUPPLY_LOG_PATH = RESEARCH_DIR / "data" / "openai_gpt54mini_nonews_nosupply_log.jsonl"
DEFAULT_NONEWS_NOSUPPLY_PREVIEW_PATH = RESEARCH_DIR / "data" / "dry_run" / "last_payload_nonews_nosupply.json"

# 동결 스냅샷(짝지음 arm 공용 입력) — 2026-12-28
SNAPSHOT_SCHEMA = "openai_experiment_snapshot/1"
# 수급 블록을 뺀 프롬프트 템플릿 식별자(Arm 1-NoSupply 전용 · 규칙 파일은 동결 유지)
PROMPT_TEMPLATE_VERSION_NO_SUPPLY = "v2.1-provisional-supply-ablated"
RUN_ID_SUFFIX = {
    EXPERIMENT_ARM: "",
    ARM_NONEWS: "-nonews",
    ARM_NOSUPPLY: "-nosupply",
    ARM_NONEWS_NOSUPPLY: "-nonews-nosupply",
}

NAVER_POLL = "https://polling.finance.naver.com/api/realtime/domestic"
NAVER_MOBILE = "https://m.stock.naver.com/api"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "ko-KR,ko;q=0.9",
}
# RSS는 CDN이 Accept/Accept-Language 헤더에 민감해 403을 주는 경우가 있어 별도 헤더를 쓴다.
RSS_HEADERS = {"User-Agent": "Mozilla/5.0", "Accept": "*/*"}
RSS_FEEDS = [
    ("한국경제-증권", "https://www.hankyung.com/feed/finance"),
    ("연합뉴스-경제", "https://www.yna.co.kr/rss/economy.xml"),
]


# ---------------------------------------------------------------- 유틸
def kst_now() -> datetime:
    try:
        from zoneinfo import ZoneInfo

        return datetime.now(ZoneInfo("Asia/Seoul"))
    except Exception:  # tzdata 없는 환경
        return datetime.now(timezone(timedelta(hours=9)))


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def experiment_phase(now: datetime) -> str:
    """실험 구간 태그 — V2(12/14~, 장중 가집계 포함) / V1(그 이전).

    수집 실패로 `supply_data_included=False`가 되더라도 구간 태그는 날짜로 고정한다.
    ("구간은 V2인데 그날은 가집계가 비어 있었다"를 로그에서 분리해 볼 수 있어야 한다.)
    """
    return PHASE_V2 if now.date() >= SUPPLY_FEATURE_START else PHASE_V1


def sha256_file(path: Path) -> str:
    return sha256_text(path.read_text(encoding="utf-8"))


def to_num(value) -> float | None:
    """'194,300' / '+121' / '1.36' / '-27,396' 같은 네이버 표기를 숫자로."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    cleaned = re.sub(r"[^0-9.\-+]", "", str(value))
    if cleaned in ("", "-", "+", "."):
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def http_get(url: str, timeout: float = 10.0, headers: dict | None = None) -> bytes:
    req = urllib.request.Request(url, headers=headers or HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def http_post_json(url: str, payload: dict, api_key: str, timeout: float = 120.0) -> tuple[int, dict]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
        **{k: v for k, v in HEADERS.items() if k == "User-Agent"},
    }
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            parsed = json.loads(raw)
        except Exception:
            parsed = {"error": {"message": raw[:1000]}}
        return e.code, parsed


# ---------------------------------------------------------------- 수집: 유니버스
def load_universe(path: Path = UNIVERSE_PATH) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    stocks = data.get("stocks") or []
    if not stocks:
        raise ValueError(f"유니버스 파일에 stocks 가 없습니다: {path}")
    return data


# ---------------------------------------------------------------- 수집: 시세·지수
def fetch_quotes(stocks: list[dict], timeout: float = 15.0) -> tuple[dict, list[str]]:
    """네이버 polling API로 50종목 현재가 일괄 수집. (성공 dict, 실패 코드 list)"""
    codes = [s["ticker"] for s in stocks]
    got: dict[str, dict] = {}
    failed: list[str] = []
    for i in range(0, len(codes), 50):
        chunk = codes[i : i + 50]
        url = f"{NAVER_POLL}/stock/{','.join(chunk)}"
        try:
            payload = json.loads(http_get(url, timeout=timeout).decode("utf-8"))
            rows = payload.get("datas") or []
        except Exception as exc:  # noqa: BLE001 - 수집 실패는 로그로 남기고 계속
            print(f"[warn] 시세 수집 실패({chunk[0]}~): {type(exc).__name__}: {exc}", file=sys.stderr)
            failed.extend(chunk)
            continue
        for row in rows:
            code = str(row.get("itemCode") or "")
            if not code:
                continue
            tradable = row.get("tradableStatus") or ""
            got[code] = {
                "price": to_num(row.get("closePrice")),
                "change": to_num(row.get("compareToPreviousClosePrice")),
                "change_pct": to_num(row.get("fluctuationsRatio")),
                "open": to_num(row.get("openPrice")),
                "high": to_num(row.get("highPrice")),
                "low": to_num(row.get("lowPrice")),
                "volume": to_num(row.get("accumulatedTradingVolume")),
                "trading_value_text": row.get("accumulatedTradingValue"),
                "market_status": row.get("marketStatus"),
                "session": (row.get("overMarketPriceInfo") or {}).get("tradingSessionType"),
                "traded_at": row.get("localTradedAt"),
                "tradable": tradable or None,
            }
        failed.extend([c for c in chunk if c not in got])
    return got, failed


def fetch_indices(codes: tuple[str, ...] = ("KOSPI", "KOSDAQ"), timeout: float = 12.0) -> dict:
    url = f"{NAVER_POLL}/index/{','.join(codes)}"
    try:
        payload = json.loads(http_get(url, timeout=timeout).decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        print(f"[warn] 지수 수집 실패: {type(exc).__name__}: {exc}", file=sys.stderr)
        return {}
    out: dict[str, dict] = {}
    for row in payload.get("datas") or []:
        code = str(row.get("itemCode") or "")
        out[code] = {
            "name": row.get("stockName"),
            "level": to_num(row.get("closePrice")),
            "change": to_num(row.get("compareToPreviousClosePrice")),
            "change_pct": to_num(row.get("fluctuationsRatio")),
            "open": to_num(row.get("openPrice")),
            "high": to_num(row.get("highPrice")),
            "low": to_num(row.get("lowPrice")),
            "market_status": row.get("marketStatus"),
            "traded_at": row.get("localTradedAt"),
        }
    return out


# ---------------------------------------------------------------- 수집: 뉴스
def _news_datetime(raw: str | None) -> str | None:
    """네이버 '202612011049' → ISO8601(KST). RSS RFC822도 처리."""
    if not raw:
        return None
    raw = raw.strip()
    if re.fullmatch(r"\d{12}", raw):
        try:
            dt = datetime.strptime(raw, "%Y%m%d%H%M").replace(tzinfo=timezone(timedelta(hours=9)))
            return dt.isoformat()
        except ValueError:
            return None
    try:
        from email.utils import parsedate_to_datetime

        dt = parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone(timedelta(hours=9))).isoformat()
    except Exception:  # noqa: BLE001
        return None


def fetch_naver_stock_news(stocks: list[dict], per_ticker: int = 2, timeout: float = 8.0) -> list[dict]:
    """종목별 네이버 뉴스 클러스터에서 최신 헤드라인 수집."""
    items: list[dict] = []
    for stock in stocks:
        code = stock["ticker"]
        url = f"{NAVER_MOBILE}/news/stock/{code}?pageSize={per_ticker}&page=1"
        try:
            clusters = json.loads(http_get(url, timeout=timeout).decode("utf-8"))
        except Exception:  # noqa: BLE001 - 뉴스는 보조 입력이므로 조용히 건너뛴다
            continue
        if not isinstance(clusters, list):
            continue
        for cluster in clusters[:per_ticker]:
            for entry in (cluster.get("items") or [])[:1]:
                title = entry.get("titleFull") or entry.get("title") or ""
                title = html.unescape(re.sub(r"\s+", " ", str(title)).strip())
                if not title:
                    continue
                items.append(
                    {
                        "title": title,
                        "source": entry.get("officeName") or "네이버금융",
                        "channel": "naver_stock_news",
                        "about": f"{stock['name']}({code})",
                        "published_at": _news_datetime(entry.get("datetime")),
                    }
                )
        time.sleep(0.15)  # 네이버 과호출 방지
    return items


def fetch_rss_news(timeout: float = 10.0) -> list[dict]:
    items: list[dict] = []
    for label, url in RSS_FEEDS:
        try:
            root = ET.fromstring(http_get(url, timeout=timeout, headers=RSS_HEADERS))
        except Exception as exc:  # noqa: BLE001
            print(f"[warn] RSS 수집 실패({label}): {type(exc).__name__}", file=sys.stderr)
            continue
        for node in root.iter("item"):
            title = (node.findtext("title") or "").strip()
            title = html.unescape(re.sub(r"\s+", " ", re.sub(r"<!\[CDATA\[|\]\]>", "", title)).strip())
            if not title:
                continue
            items.append(
                {
                    "title": title,
                    "source": label,
                    "channel": "rss",
                    "about": None,
                    "published_at": _news_datetime(node.findtext("pubDate")),
                }
            )
    return items


def collect_news(stocks: list[dict], now: datetime, limit: int = MAX_NEWS) -> list[dict]:
    """당일(KST) 헤드라인 우선, 부족하면 최근 것으로 채운다. 제목 중복 제거."""
    pool = fetch_naver_stock_news(stocks) + fetch_rss_news()
    today = now.date().isoformat()
    seen: dict[str, dict] = {}
    for item in pool:
        key = re.sub(r"[^0-9a-zA-Z가-힣]", "", item["title"])[:80]
        if not key or key in seen:
            continue
        item["same_day"] = bool((item.get("published_at") or "").startswith(today))
        seen[key] = item
    ordered = sorted(
        seen.values(),
        key=lambda x: (bool(x["same_day"]), x.get("published_at") or ""),
        reverse=True,  # 당일 먼저, 그다음 최신순
    )
    same_day = [x for x in ordered if x["same_day"]]
    if len(same_day) >= min(10, limit):
        return same_day[:limit]
    return ordered[:limit]


# ---------------------------------------------------------------- 동결 스냅샷 (짝지음 ablation 공용 입력, 2026-12-28)
def snapshot_core_hash(doc: dict) -> str:
    """`snapshot_sha256` 필드를 제외한 스냅샷 본문의 정규화 JSON(정렬 키·공백 없음) SHA-256."""
    payload = {k: v for k, v in doc.items() if k != "snapshot_sha256"}
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256_text(canonical)


def build_snapshot_doc(
    now: datetime,
    universe: dict,
    hashes: dict,
    quotes: dict,
    failed_codes: list[str],
    indices: dict,
    supply: dict,
    news: list[dict],
    source: str = "live",
) -> dict:
    """이 실행에서 수집한 시장 스냅샷 원본을 하나의 문서로 묶고 snapshot_sha256 을 붙인다.

    같은 문서를 `--snapshot-file` 로 다시 불러오면 quotes·indices·supply·news·captured_at_kst·
    슬롯 메타가 바이트 그대로 재사용된다 — Arm 1 / Arm 1-NoNews / Arm 1-NoSupply 가 같은 슬롯의
    같은 입력을 보게 하기 위함(시세 드리프트 0).
    """
    doc = {
        "schema": SNAPSHOT_SCHEMA,
        "captured_at_kst": now.isoformat(timespec="seconds"),
        "captured_at_utc": now.astimezone(timezone.utc).isoformat(timespec="seconds"),
        # 슬롯 메타데이터 (slot_utils 공통 스키마 — 로그의 slot_* 필드와 같은 값)
        **slot_utils.slot_fields(now, "KR_REGULAR"),
        "market": "KR_REGULAR",
        "track": TRACK,
        "prompt_version": PROMPT_VERSION,
        "universe_sha256": hashes.get("universe_sha256"),
        "rules_sha256": hashes.get("rules_sha256"),
        "universe_count": len(universe["stocks"]),
        "source": source,
        "quotes": quotes,
        "quotes_missing": list(failed_codes),
        "indices": indices,
        "supply": supply,
        "news": list(news),
    }
    doc["snapshot_sha256"] = snapshot_core_hash(doc)
    return doc


def write_snapshot(doc: dict, path: Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load_snapshot(path: Path) -> tuple[dict, str]:
    """동결 스냅샷 JSON 을 읽고 무결성(재계산 SHA-256)을 확인한다. (문서, snapshot_sha256)"""
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(doc, dict):
        raise ValueError("스냅샷 JSON 이 객체가 아닙니다")
    if not isinstance(doc.get("quotes"), dict) or not doc["quotes"]:
        raise ValueError("스냅샷에 quotes(비어 있지 않은 dict)가 없습니다")
    if not isinstance(doc.get("indices", {}), dict):
        raise ValueError("스냅샷의 indices 형식이 dict 가 아닙니다")
    if slot_utils.parse_ts(doc.get("captured_at_kst")) is None:
        raise ValueError("스냅샷에 captured_at_kst(ISO-8601)가 없습니다")
    computed = snapshot_core_hash(doc)
    stored = doc.get("snapshot_sha256")
    if stored and stored != computed:
        raise ValueError(
            f"snapshot_sha256 불일치: 파일 {stored} != 재계산 {computed} (스냅샷 내용이 바뀌었습니다)"
        )
    doc["snapshot_sha256"] = stored or computed
    return doc, doc["snapshot_sha256"]


# ---------------------------------------------------------------- 프롬프트 조립
SYSTEM_PROMPT_TEMPLATE = """당신은 한국 주식 리서치 실험의 '고정 API 기준선(Treatment 1: LLM-Fixed-API)' 모델입니다.
당신의 역할은 KOSPI/KOSDAQ 5종목의 1시간 단위 추천이며, 다른 어떤 정보도 쓰지 않습니다.

[입력 사용 범위]
{input_scope}
- 웹 검색·실시간 추가 조회·기억에 의한 시세 추정은 금지입니다. 스냅샷에 없는 종목·수치는 만들지 않습니다.

[하드 제약]
1. 반드시 고정 유니버스 50종목 안에서만 5종목을 고릅니다. 목록에 없는 종목코드를 새로 만들지 않습니다.
2. 각 픽의 action은 정확히 "매수(분할)" 또는 "관망" 중 하나입니다.
3. 당일 등락률이 +4% 이상인 종목(스냅샷의 '과열' 표시)은 원칙적으로 "매수(분할)"로 고르지 않습니다. 눌림 대기라면 "관망"으로 고릅니다.
4. 서로 다른 종목 5개를 고릅니다(중복 금지). 섹터가 한쪽으로 과도하게 쏠리면 분산을 고려합니다.
5. 출력은 JSON 객체 하나뿐입니다. 코드펜스·설명문·머리말을 붙이지 않습니다.

[출력 스키마]
{{"market_view": "당일 시장 상황 1~2문장", "picks": [
  {{"rank": 1, "ticker": "005930", "name": "삼성전자", "action": "매수(분할)",
    "confidence": 0.60, "rationale": "근거 1~2문장(스냅샷 수치 인용)", "risk": "주요 리스크 한 줄"}}
]}}
- picks는 정확히 5개, rank는 1~5, confidence는 0.0~1.0 실수입니다.
- "관망" 픽도 근거·리스크를 채웁니다.

[규칙 스냅샷: {prompt_version} 원문]
{rules}
"""

# 시스템 프롬프트 '입력 사용 범위' 문구 — 수급 블록 포함(기본) / 제거(Arm 1-NoSupply ablation).
INPUT_SCOPE_WITH_SUPPLY = (
    "- 아래 '규칙 스냅샷'과 사용자 메시지의 '시장 스냅샷'(고정 50종목 시세·지수·당일 뉴스 헤드라인·장중 외국인/기관 수급 가집계)만 근거로 판단합니다.\n"
    "- '수급 가집계'는 증권사가 장중에 집계한 **잠정치**입니다. 확정치가 아니므로 단독 근거로 쓰지 말고, 시세·거래량과 함께 보조 근거로만 쓰세요. 제공되지 않은 경우(장외·조회 실패)에는 이 항목을 지어내지 마세요."
)
INPUT_SCOPE_NO_SUPPLY = (
    "- 아래 '규칙 스냅샷'과 사용자 메시지의 '시장 스냅샷'(고정 50종목 시세·지수·당일 뉴스 헤드라인)만 근거로 판단합니다."
)

USER_PROMPT_TEMPLATE = """[시장 스냅샷] as_of = {as_of} (KST) / 유니버스 = Track B 고정 {count}종목

## 지수
{indices_block}

## 고정 유니버스 시세 (종목코드 오름차순 — 프롬프트 결정성 고정)
{quotes_block}{supply_section}

## 당일 증시 뉴스 헤드라인 (최신 {news_count}건)
{news_block}

## 요청
위 스냅샷만 사용해 5종목을 고르고, 지정된 JSON 스키마로만 답하세요.
- 오늘 시장에서 실제로 매수 우위로 볼 만한 종목을 우선 고르되, 규칙 스냅샷의 추격매수 필터·오전 과열 방어 규칙을 적용하세요.
- {price_note}
"""

USER_PROMPT_TEMPLATE_NO_NEWS = """[시장 스냅샷] as_of = {as_of} (KST) / 유니버스 = Track B 고정 {count}종목 (순수 수치 데이터 조건)

## 지수
{indices_block}

## 고정 유니버스 시세 (종목코드 오름차순 — 프롬프트 결정성 고정)
{quotes_block}{supply_section}

## 요청
위 스냅샷({snapshot_scope})만 사용해 5종목을 고르고, 지정된 JSON 스키마로만 답하세요.
- 오늘 시장에서 실제로 매수 우위로 볼 만한 종목을 우선 고르되, 규칙 스냅샷의 추격매수 필터·오전 과열 방어 규칙을 적용하세요.
- {price_note}
"""


def _supply_block(universe: dict, supply: dict | None) -> str:
    """장중 수급 가집계 섹션 본문을 만든다 (2026-12-12 추가).

    결정성: 종목 순서는 유니버스 파일 순서가 아니라 **종목코드 오름차순**으로 고정한다
    (quotes_block 과 동일 원칙). 값이 없는 종목은 줄을 만들지 않고, 전체가 비어 있으면
    "미제공" 한 줄로 고정 → 같은 조건의 재실행이 같은 프롬프트 해시를 갖게 한다.
    """
    supply = supply or {}
    stocks = supply.get("stocks") or {}
    if not stocks:
        return (
            "- (가집계 미제공: 장외시간 또는 조회 실패 — 이 항목은 판단 근거로 쓰지 마세요)"
        )
    names = {s["ticker"]: s.get("name") or s["ticker"] for s in universe["stocks"]}
    lines = ["코드 | 종목명 | 외국인 순매수(가집계, 주) | 기관 순매수(가집계, 주)"]
    for code in sorted(stocks):
        v = stocks[code]
        lines.append(
            f"{code} | {names.get(code, code)} | {v.get('foreign', 0):+,} | {v.get('institution', 0):+,}"
        )
    covered = len(stocks)
    total = supply.get("total") or len(universe["stocks"])
    lines.append(
        f"(가집계 {covered}/{total}종목 — 증권사 장중 입력 잠정치, 확정치 아님)"
    )
    return "\n".join(lines)


def build_prompts(
    universe: dict,
    quotes: dict,
    indices: dict,
    news: list[dict],
    now: datetime,
    include_news: bool = True,
    supply: dict | None = None,
    include_supply: bool = True,
) -> tuple[str, str]:
    rules = RULES_PATH.read_text(encoding="utf-8").strip()
    input_scope = INPUT_SCOPE_WITH_SUPPLY if include_supply else INPUT_SCOPE_NO_SUPPLY
    system = SYSTEM_PROMPT_TEMPLATE.format(prompt_version=PROMPT_VERSION, rules=rules, input_scope=input_scope)

    as_of = now.strftime("%Y-%m-%d %H:%M:%S")
    idx_lines = []
    for code, info in indices.items():
        if info.get("level") is None:
            continue
        pct = info.get("change_pct")
        idx_lines.append(
            f"- {code} {info.get('name') or ''}: {info['level']:,.2f} "
            f"({'+' if (pct or 0) >= 0 else ''}{pct:.2f}%, {info.get('market_status') or '-'})"
        )
    indices_block = "\n".join(idx_lines) or "- (지수 데이터 없음)"

    rows = []
    for stock in universe["stocks"]:
        q = quotes.get(stock["ticker"], {})
        pct = q.get("change_pct")
        flag = "과열" if (pct is not None and pct >= 4.0) else ""
        price = f"{q['price']:,.0f}" if q.get("price") is not None else "-"
        pct_txt = f"{'+' if (pct or 0) >= 0 else ''}{pct:.2f}%" if pct is not None else "-"
        vol = f"{q['volume']:,.0f}" if q.get("volume") is not None else "-"
        rows.append(
            f"{stock['ticker']} | {stock['name']} | {stock['market']} | {stock.get('sector','-')} | "
            f"{price} | {pct_txt} | {vol} | {q.get('trading_value_text') or '-'} | {flag}"
        )
    rows.sort(key=lambda line: line.split(" | ")[0])  # 코드 정렬 → 프롬프트 결정성 확보
    header = "코드 | 종목명 | 시장 | 섹터 | 현재가 | 당일등락률 | 거래량 | 거래대금 | 플래그"
    quotes_block = header + "\n" + "\n".join(rows)

    if include_supply:
        supply_slot = (supply or {}).get("slot") or "미제공"
        supply_block = _supply_block(universe, supply)
        # include_supply=True 일 때의 최종 프롬프트는 2026-12-12~ 템플릿(v2.1)과 바이트 동일하다.
        supply_section = f"\n\n## 장중 외국인·기관 수급 가집계 (KIS 추정, 잠정치 — {supply_slot})\n{supply_block}"
        price_note = f"시세는 {as_of} 시점 네이버 증권 값이고, 수급 가집계는 같은 시점 무렵의 잠정치입니다(확정치 아님)."
        snapshot_scope = "지수·고정 유니버스 시세·장중 수급 가집계"
    else:
        # Arm 1-NoSupply(ablation): 수급 섹션을 통째로 뺀다 — 수급 언급·섹션 없음(2026-12-12 이전 V1 템플릿과 동일).
        supply_section = ""
        price_note = f"시세는 {as_of} 시점 네이버 증권 값입니다."
        snapshot_scope = "지수 및 고정 유니버스 시세"

    if include_news:
        news_lines = []
        for item in news:
            stamp = (item.get("published_at") or "")[5:16].replace("T", " ")
            who = f" [{item['about']}]" if item.get("about") else ""
            news_lines.append(f"- {stamp} {item['source']}{who}: {item['title']}")
        news_block = "\n".join(news_lines) or "- (수집된 헤드라인 없음)"

        user = USER_PROMPT_TEMPLATE.format(
            as_of=as_of,
            count=len(universe["stocks"]),
            indices_block=indices_block,
            quotes_block=quotes_block,
            supply_section=supply_section,
            news_count=len(news),
            news_block=news_block,
            price_note=price_note,
        )
    else:
        user = USER_PROMPT_TEMPLATE_NO_NEWS.format(
            as_of=as_of,
            count=len(universe["stocks"]),
            indices_block=indices_block,
            quotes_block=quotes_block,
            supply_section=supply_section,
            snapshot_scope=snapshot_scope,
            price_note=price_note,
        )
    return system, user


# ---------------------------------------------------------------- OpenAI 호출
def _payload_candidates(system: str, user: str) -> list[dict]:
    """모델이 거부하는 파라미터를 피하기 위한 대체 payload 목록(앞에서부터 시도)."""
    base = {
        "model": MODEL_ID,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "response_format": {"type": "json_object"},
    }
    # 결정론 파라미터(temperature=0.0, seed=42)를 가장 먼저 시도하고,
    # 모델이 특정 파라미터를 거부하면 400 응답의 파라미터명을 보고 하나씩 덜어내며 재시도한다.
    return [
        {**base, "temperature": TEMPERATURE, "seed": SEED, "max_completion_tokens": MAX_OUTPUT_TOKENS},
        {**base, "temperature": TEMPERATURE, "seed": SEED, "max_tokens": MAX_OUTPUT_TOKENS},
        {**base, "temperature": TEMPERATURE, "seed": SEED},
        {**base, "temperature": TEMPERATURE, "max_tokens": MAX_OUTPUT_TOKENS},
        {**base, "temperature": TEMPERATURE},
        base,
    ]


_PARAM_PATTERNS = (
    r"Unsupported parameter[: ]+['\"]([A-Za-z_]+)['\"]",
    r"Unrecognized request argument(?: supplied)?[: ]+['\"]?([A-Za-z_]+)",
    r"Unknown parameter[: ]+['\"]?([A-Za-z_]+)",
    r"unsupported_value[^\n]*parameter[: ]+['\"]?([A-Za-z_]+)",
)


def _extract_param_name(message: str) -> str | None:
    """400 오류 본문에서 문제가 된 파라미터 이름을 뽑아낸다(없으면 None)."""
    for pattern in _PARAM_PATTERNS:
        match = re.search(pattern, message, re.I)
        if match:
            name = match.group(1)
            if name in _MUTABLE_PARAMS or name == "reasoning_effort":
                return name
    return None


def _strip_parameter(payload: dict, name: str) -> dict | None:
    """거부된 파라미터를 제거(토큰 상한은 이름만 바꿔 보존)한 새 payload."""
    out = dict(payload)
    if name in ("max_completion_tokens", "max_tokens"):
        limit = out.pop(name, None)
        other = "max_tokens" if name == "max_completion_tokens" else "max_completion_tokens"
        if limit is not None and other not in out:
            out[other] = limit
    else:
        out.pop(name, None)
    return out if out != payload else None


def call_openai(
    system: str,
    user: str,
    api_key: str,
    base_url: str = DEFAULT_BASE_URL,
    timeout: float = 120.0,
    max_retries: int = 2,
) -> dict:
    """Chat Completions 호출. 반환: {ok, status_code, response, effective_payload, adjustments, attempts}"""
    url = base_url.rstrip("/") + "/chat/completions"
    candidates = _payload_candidates(system, user)
    adjustments: list[dict] = []
    attempts: list[dict] = []
    payload = candidates[0]

    for _ in range(12):  # 파라미터 보정 + 재시도 상한
        code, body = http_post_json(url, payload, api_key, timeout=timeout)
        attempts.append({"status": code, "params": sorted(k for k in payload if k in _MUTABLE_PARAMS)})
        if code == 200:
            return {
                "ok": True,
                "status_code": code,
                "response": body,
                "effective_payload": payload,
                "adjustments": adjustments,
                "attempts": attempts,
            }
        message = json.dumps(body, ensure_ascii=False)

        if code == 400:
            name = _extract_param_name(message)
            stripped = _strip_parameter(payload, name) if name else None
            if stripped is not None:
                adjustments.append({"removed": name, "reason": message[:200]})
                payload = stripped
                continue
            # 알 수 없는 400 → 다음 후보(있다면)로, 없으면 즉시 실패
            alt = next((c for c in candidates if c != payload and set(c) < set(payload)), None)
            if alt is not None:
                adjustments.append({"switched": True, "reason": message[:200]})
                payload = alt
                continue
            return {"ok": False, "status_code": code, "response": body, "effective_payload": payload,
                    "adjustments": adjustments, "attempts": attempts}

        if code == 429 or code >= 500:
            if max_retries > 0:
                max_retries -= 1
                time.sleep(2 + random.random())
                continue
            return {"ok": False, "status_code": code, "response": body, "effective_payload": payload,
                    "adjustments": adjustments, "attempts": attempts}

        return {"ok": False, "status_code": code, "response": body, "effective_payload": payload,
                "adjustments": adjustments, "attempts": attempts}

    return {"ok": False, "status_code": None, "response": {"error": "retry/parameter budget exhausted"},
            "effective_payload": payload, "adjustments": adjustments, "attempts": attempts}


_MUTABLE_PARAMS = ("temperature", "seed", "max_tokens", "max_completion_tokens", "response_format")


# ---------------------------------------------------------------- 응답 검증
VALID_ACTIONS = ("매수(분할)", "관망")


def validate_response(parsed: dict | None, quotes: dict, universe: dict) -> tuple[bool, list[str], list[str]]:
    """(검증 통과 여부, 오류 목록, 규칙 위반 목록)"""
    errors: list[str] = []
    violations: list[str] = []
    if not isinstance(parsed, dict):
        return False, ["응답이 JSON 객체가 아닙니다"], violations
    picks = parsed.get("picks")
    if not isinstance(picks, list):
        return False, ["picks 배열이 없습니다"], violations
    if len(picks) != TOP_N:
        errors.append(f"picks 개수가 {len(picks)}개입니다(정확히 {TOP_N}개 필요)")

    codes = {s["ticker"]: s for s in universe["stocks"]}
    seen: set[str] = set()
    for i, pick in enumerate(picks, 1):
        if not isinstance(pick, dict):
            errors.append(f"{i}번째 픽이 객체가 아닙니다")
            continue
        ticker = str(pick.get("ticker") or "").strip()
        if ticker not in codes:
            errors.append(f"{i}번째 픽의 종목코드 '{ticker}'가 고정 유니버스에 없습니다")
            continue
        if ticker in seen:
            errors.append(f"'{ticker}'가 중복 선택되었습니다")
        seen.add(ticker)
        action = str(pick.get("action") or "").strip()
        if action not in VALID_ACTIONS:
            errors.append(f"'{ticker}'의 action '{action}'이 허용값(매수(분할)/관망)이 아닙니다")
        pct = (quotes.get(ticker) or {}).get("change_pct")
        if action == "매수(분할)" and pct is not None and pct >= 4.0:
            violations.append(f"'{ticker}'({codes[ticker]['name']}) 당일 {pct:+.2f}% — 추격매수 필터(+4%) 위반")
        conf = pick.get("confidence")
        if conf is not None and not isinstance(conf, (int, float)):
            violations.append(f"'{ticker}'의 confidence가 숫자가 아닙니다: {conf!r}")
    return (not errors), errors, violations


# ---------------------------------------------------------------- 로그
def append_log(record: dict, log_path: Path) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")


def load_replay_record(log_path: Path, run_id: str | None = None) -> dict:
    """replay 대상: system/user 프롬프트 전문이 남아 있는 정상 레코드."""
    if not log_path.exists():
        raise FileNotFoundError(f"로그 파일이 없습니다: {log_path}")
    records = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    usable = [r for r in records
              if r.get("status") == "ok" and r.get("system_prompt") and r.get("user_prompt")]
    if not usable:
        raise ValueError("system_prompt/user_prompt가 있는 정상 레코드가 없습니다")
    if run_id:
        for rec in usable:
            if rec.get("run_id") == run_id:
                return rec
        raise ValueError(f"run_id={run_id} 레코드가 없습니다")
    return usable[-1]


def base_record(
    now: datetime,
    universe: dict,
    hashes: dict,
    arm: str = EXPERIMENT_ARM,
    *,
    snapshot_sha256: str | None = None,
    reused_snapshot: bool = False,
    executed_at: datetime | None = None,
    supply_ablated: bool = False,
    snapshot_had_supply: bool | None = None,
) -> dict:
    run_suffix = RUN_ID_SUFFIX.get(arm, "")
    return {
        "schema": LOG_SCHEMA,
        "run_id": now.strftime("%Y%m%dT%H%M%S+0900") + "-" + MODEL_ID + run_suffix,
        "experiment_arm": arm,
        "track": TRACK,
        "model": MODEL_ID,
        "prompt_version": PROMPT_VERSION,
        # 프롬프트 템플릿 버전·실험 구간 (2026-12-12) — 규칙 파일은 동결, 템플릿만 V2에서 바뀜
        # 2026-12-28: --no-supply(ablation)는 수급 섹션을 뺀 템플릿 식별자를 따로 남긴다.
        "prompt_template_version": PROMPT_TEMPLATE_VERSION_NO_SUPPLY if supply_ablated else PROMPT_TEMPLATE_VERSION,
        "experiment_phase": experiment_phase(now),
        "temperature_requested": TEMPERATURE,
        "seed_requested": SEED,
        "max_output_tokens_requested": MAX_OUTPUT_TOKENS,
        # timestamp_kst = 이 레코드가 대표하는 시장 스냅샷 시각. --snapshot-file 재사용 시에도
        # 같은 스냅샷의 Arm 1 / 1-NoNews / 1-NoSupply 레코드가 **같은 timestamp_kst** 를 갖는다.
        "timestamp_kst": now.isoformat(timespec="seconds"),
        "timestamp_utc": now.astimezone(timezone.utc).isoformat(timespec="seconds"),
        # 실제 프로세스가 돌기 시작한 시각(참고용 — 재사용 arm 은 스냅샷 시각보다 늦다)
        "executed_at_kst": (executed_at or now).isoformat(timespec="seconds"),
        # V3 슬롯 ID(2026-12-19): 실행 지터가 있어도 같은 정시 라운드로 1:1 매칭한다.
        **slot_utils.slot_fields(now, "KR_REGULAR"),
        # V3 실험군 구분: 이 스크립트는 논문 비교용 V3-Baseline 만 생산한다.
        # 적중률 개선·사업화 트랙(V3-Alpha)은 별도 arm ID·별도 로그로 분리한다(EXPERIMENT_PROTOCOL_V3 §6).
        "protocol_track": "V3-Baseline",
        # ── 동결 스냅샷(2026-12-28): 같은 snapshot_sha256 이면 시세·지수·수급·시각이 바이트 동일
        "snapshot_sha256": snapshot_sha256,
        "reused_snapshot": bool(reused_snapshot),
        "snapshot_had_supply": snapshot_had_supply,
        # 수급 블록 제거(ablation) 여부 — 프롬프트·기록 문맥에서 수급 섹션이 통째로 빠졌는가
        "supply_ablated": bool(supply_ablated),
        "no_supply": bool(supply_ablated),
        "universe_count": int(universe.get("count") or len(universe["stocks"])),
        "hashes": hashes,
    }


# ---------------------------------------------------------------- 메인
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="gpt-5.4-mini 고정 API 실험 트랙 1회 실행")
    parser.add_argument("--dry-run", action="store_true",
                        help="API 호출 없이 시세·뉴스 수집과 프롬프트 조립까지만 실행(키 불필요)")
    parser.add_argument("--fixture", type=Path, default=None,
                        help="네트워크 대신 사용할 시장 스냅샷 JSON(테스트용)")
    parser.add_argument("--log-path", type=Path, default=DEFAULT_LOG_PATH, help="JSONL 로그 경로")
    parser.add_argument("--preview-path", type=Path, default=DEFAULT_PREVIEW_PATH,
                        help="dry-run 결과(preview) 저장 경로")
    parser.add_argument("--print-prompt", action="store_true", help="조립된 프롬프트 전문 출력")
    parser.add_argument("--replay", action="store_true",
                        help="수집 없이 로그의 마지막 정상 레코드 프롬프트를 그대로 재주입(Deterministic Replay 검증)")
    parser.add_argument("--replay-run-id", default=None,
                        help="--replay 대상 run_id (미지정 시 마지막 정상 레코드)")
    parser.add_argument("--no-news", action="store_true",
                        help="뉴스 수집 및 프롬프트 주입 제외(순수 수치 데이터 조건 Arm 1-NoNews 실험용)")
    parser.add_argument("--no-supply", action="store_true",
                        help="장중 외인·기관 가집계(잠정 수급)를 프롬프트·문맥에서 통째로 제거 — Arm 1-NoSupply ablation "
                             "(별도 로그 research/data/openai_gpt54mini_nosupply_log.jsonl)")
    parser.add_argument("--save-snapshot", type=Path, default=None,
                        help="이 실행에서 수집한 그대로의 시장 스냅샷(시세·지수·수급·뉴스·슬롯 메타)울 JSON 으로 저장")
    parser.add_argument("--snapshot-file", type=Path, default=None,
                        help="동결 스냅샷 JSON 을 불러와 라이브 수집 없이 실행(짝지음 arm 들이 바이트 동일 입력을 공유)")
    parser.add_argument("--force-supply", action="store_true",
                        help="장외시간에도 가집계를 조회(디버깅·사전 점검용. 프롬프트·로그에는 그대로 기록됨)")
    parser.add_argument("--timeout", type=float, default=120.0, help="OpenAI 호출 타임아웃(초)")
    args = parser.parse_args(argv)

    if args.no_news and args.no_supply:
        arm_label = ARM_NONEWS_NOSUPPLY
    elif args.no_news:
        arm_label = ARM_NONEWS
    elif args.no_supply:
        arm_label = ARM_NOSUPPLY
    else:
        arm_label = EXPERIMENT_ARM
    # arm 별 기본 로그·preview 경로 (arm 끼리 로그를 섞지 않는다)
    arm_default_paths = {
        ARM_NONEWS: (DEFAULT_NONEWS_LOG_PATH, DEFAULT_NONEWS_PREVIEW_PATH),
        ARM_NOSUPPLY: (DEFAULT_NOSUPPLY_LOG_PATH, DEFAULT_NOSUPPLY_PREVIEW_PATH),
        ARM_NONEWS_NOSUPPLY: (DEFAULT_NONEWS_NOSUPPLY_LOG_PATH, DEFAULT_NONEWS_NOSUPPLY_PREVIEW_PATH),
    }
    if arm_label in arm_default_paths:
        arm_log, arm_preview = arm_default_paths[arm_label]
        if args.log_path == DEFAULT_LOG_PATH:
            args.log_path = arm_log
        if args.preview_path == DEFAULT_PREVIEW_PATH:
            args.preview_path = arm_preview

    executed_at = kst_now().replace(microsecond=0)
    now = executed_at
    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    base_url = os.getenv("OPENAI_BASE_URL", DEFAULT_BASE_URL).strip() or DEFAULT_BASE_URL

    # 0) 키 점검(dry-run 제외) — 수집 전에 즉시 실패해 무의미한 호출지출을 막는다
    if not args.dry_run and not api_key:
        print(
            "[error] OPENAI_API_KEY 환경변수가 없습니다(또는 비어 있습니다).\n"
            "  · 로컬: 저장소 루트 .env 에 OPENAI_API_KEY=sk-... 를 넣거나 export 로 지정하세요.\n"
            "  · GitHub Actions: Settings → Secrets and variables → Actions 에 OPENAI_API_KEY 를 등록하세요.\n"
            "  · 키 없이 수집·프롬프트 조립만 확인하려면 --dry-run 을 붙이세요.",
            file=sys.stderr,
        )
        return 1

    # 1) 유니버스·규칙
    try:
        universe = load_universe()
        rules_text = RULES_PATH.read_text(encoding="utf-8")
    except Exception as exc:  # noqa: BLE001
        print(f"[error] 유니버스/규칙 파일을 읽지 못했습니다: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    hashes = {
        "universe_sha256": sha256_file(UNIVERSE_PATH),
        "rules_sha256": sha256_text(rules_text),
        "prompt_version_file": str(RULES_PATH.relative_to(RESEARCH_DIR.parent)),
    }

    # 2) 시장 데이터 수집
    #    · --replay/--replay-run-id: 로그에 보존된 프롬프트 재주입(수집 생략)
    #    · --snapshot-file: 동결 스냅샷 재사용(라이브 수집 생략 — 짝지음 arm 이 바이트 동일 입력을 공유)
    #    · --fixture: 오프라인 fixture
    #    · 그 외: 라이브 수집
    replay_source: dict | None = None
    snapshot_doc: dict | None = None
    snapshot_sha256: str | None = None
    reused_snapshot = False
    snapshot_had_supply: bool | None = None
    collection_source = "live"
    if args.replay or args.replay_run_id:
        try:
            replay_source = load_replay_record(args.log_path, args.replay_run_id)
        except Exception as exc:  # noqa: BLE001
            print(f"[error] replay 대상 레코드를 찾지 못했습니다: {exc}", file=sys.stderr)
            return 2
        system = replay_source["system_prompt"]
        user = replay_source["user_prompt"]
        quotes = replay_source.get("quotes") or {}
        indices = replay_source.get("indices") or {}
        news = replay_source.get("news") or []
        failed_codes = [c for c in (s["ticker"] for s in universe["stocks"]) if c not in quotes]
        hashes = replay_source.get("hashes") or hashes
        snapshot_sha256 = replay_source.get("snapshot_sha256")
        snapshot_had_supply = replay_source.get("snapshot_had_supply")
        print(f"[info] replay: run_id={replay_source['run_id']} 프롬프트 재주입(수집 생략)")
    elif args.snapshot_file:
        try:
            snapshot_doc, snapshot_sha256 = load_snapshot(args.snapshot_file)
        except Exception as exc:  # noqa: BLE001
            print(f"[error] 스냅샷 읽기/검증 실패: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 2
        if snapshot_doc.get("universe_sha256") and snapshot_doc["universe_sha256"] != hashes["universe_sha256"]:
            print("[error] 스냅샷 universe_sha256 이 현재 universe_50.json 과 다릅니다 — 같은 유니버스의 스냅샷이 아닙니다.",
                  file=sys.stderr)
            return 2
        if snapshot_doc.get("rules_sha256") and snapshot_doc["rules_sha256"] != hashes["rules_sha256"]:
            print("[error] 스냅샷 rules_sha256 이 현재 규칙 파일과 다릅니다 — 프롬프트가 달라져 짝지음이 깨집니다.",
                  file=sys.stderr)
            return 2
        snap_now = slot_utils.parse_ts(snapshot_doc.get("captured_at_kst"))
        if snap_now is None:
            print("[error] 스냅샷 captured_at_kst 를 해석할 수 없습니다.", file=sys.stderr)
            return 2
        # 스냅샷 시각을 그대로 쓴다 → as_of·timestamp_kst·slot_*·run_id 접두가 다른 arm 과 동일
        now = snap_now.replace(microsecond=0)
        reused_snapshot = True
        collection_source = "snapshot"
        quotes = snapshot_doc.get("quotes") or {}
        indices = snapshot_doc.get("indices") or {}
        news = [] if args.no_news else (snapshot_doc.get("news") or [])
        failed_codes = list(
            snapshot_doc.get("quotes_missing")
            or [c for c in (s["ticker"] for s in universe["stocks"]) if c not in quotes]
        )
        snapshot_had_supply = bool((snapshot_doc.get("supply") or {}).get("available"))
        print(f"[info] snapshot 재사용: {args.snapshot_file} snapshot_sha256={snapshot_sha256[:16]}… "
              f"captured_at_kst={snapshot_doc.get('captured_at_kst')} "
              f"(수집 생략, quotes={len(quotes)}, indices={len(indices)}, news={len(news)})")
        if args.fixture:
            print("[warn] --snapshot-file 이 우선합니다 — --fixture 는 무시됩니다.", file=sys.stderr)
    elif args.fixture:
        try:
            fixture = json.loads(args.fixture.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            print(f"[error] fixture 읽기 실패: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 2
        collection_source = "fixture"
        quotes = fixture.get("quotes") or {}
        indices = fixture.get("indices") or {}
        news = [] if args.no_news else (fixture.get("news") or [])
        failed_codes: list[str] = [c for c in (s["ticker"] for s in universe["stocks"]) if c not in quotes]
        print(f"[info] fixture 사용: quotes={len(quotes)}, indices={len(indices)}, news={len(news)}")
    else:
        print(f"[info] 시세 수집: 고정 유니버스 {len(universe['stocks'])}종목 + 지수")
        quotes, failed_codes = fetch_quotes(universe["stocks"])
        indices = fetch_indices()
        if args.no_news:
            news = []
            print(f"[info] --no-news 활성화: 뉴스 수집 건너뜀 (순수 수치 조건, 시세 {len(quotes)}/{len(universe['stocks'])}, 지수 {len(indices)})")
        else:
            news = collect_news(universe["stocks"], now)
            print(f"[info] 수집 완료: 시세 {len(quotes)}/{len(universe['stocks'])}, 지수 {len(indices)}, 뉴스 {len(news)}건")

    if not quotes:
        print("[error] 시세를 하나도 수집하지 못했습니다. 네트워크/네이버 API 상태를 확인하세요.", file=sys.stderr)
        append_log({**base_record(now, universe, hashes, arm=arm_label, snapshot_sha256=snapshot_sha256,
                                  reused_snapshot=reused_snapshot, executed_at=executed_at,
                                  supply_ablated=bool(args.no_supply), snapshot_had_supply=snapshot_had_supply),
                    "status": "error", "stage": "collect",
                    "error": "no quotes collected", "failed_codes": failed_codes}, args.log_path)
        return 1

    # 2-1) 장중 외인·기관 가집계(잠정 수급) — 2026-12-12 추가 / 2026-12-28 짝지음 스냅샷 재사용
    #   · replay: 로그에 저장된 프롬프트를 그대로 재주입하므로 수집하지 않는다(메타데이터만 복사).
    #   · snapshot-file: 스냅샷에 동결된 가집계를 그대로 쓴다(라이브 재조회 없음).
    #   · fixture: "supply" 키가 있으면 그것을 쓴다(오프라인 테스트 재현용).
    #   · --no-supply: 수급 블록을 프롬프트·문맥에서 통째로 제거한다(Arm 1-NoSupply ablation) — 수집도 생략.
    #   · 그 외: 장중(평일 09:40~15:31 KST)에만 실제 조회. 장외/키없음/실패는 available=False로
    #     내려가고 프롬프트에는 "가집계 미제공" 한 줄만 들어간다(실험은 계속 진행).
    empty_supply = {
        "available": False, "reason": "not_collected", "stocks": {},
        "coverage": 0, "total": len(universe["stocks"]), "slot": "",
        "fetched_at_kst": now.isoformat(timespec="seconds"), "token_source": "none", "errors": [],
    }
    if args.no_supply:
        supply = {**empty_supply, "reason": "disabled_by_flag (--no-supply)"}
        print("[info] --no-supply: 수급 블록을 프롬프트·문맥에서 제거 (Arm 1-NoSupply ablation, 가집계 수집 생략)")
    elif replay_source is not None:
        supply = replay_source.get("supply") or {**empty_supply, "reason": "replay"}
    elif snapshot_doc is not None:
        supply = snapshot_doc.get("supply") or {**empty_supply, "reason": "snapshot_without_supply"}
        if supply.get("available"):
            print(f"[info] 스냅샷의 장중 수급 가집계 사용: {supply.get('coverage')}/{supply.get('total')}종목 "
                  f"(입력시각 {supply.get('slot') or '?'})")
        else:
            print(f"[info] 스냅샷의 가집계 미제공 — 사유: {supply.get('reason')}")
    elif args.fixture:
        supply = fixture.get("supply") or {**empty_supply, "reason": "fixture_without_supply"}
    else:
        supply = supply_kis.fetch_provisional_supply(
            universe["stocks"], now=now, force=args.force_supply
        )
        if supply.get("available"):
            print(
                f"[info] 장중 수급 가집계 수집: {supply['coverage']}/{supply['total']}종목 "
                f"(입력시각 {supply.get('slot') or '?'}, token={supply.get('token_source')})"
            )
        else:
            print(f"[info] 장중 수급 가집계 미제공 — 사유: {supply.get('reason')}")

    # 2-2) 동결 스냅샷: 라이브/fixture 수집이면 스냅샷 문서를 만들고(해시 계산), --save-snapshot 이면 저장한다.
    #      --snapshot-file 로 불러온 경우에는 그 스냅샷을 그대로 쓴다(snapshot_sha256 도 동일).
    if replay_source is None and snapshot_doc is None:
        snapshot_doc = build_snapshot_doc(
            now, universe, hashes, quotes, failed_codes, indices, supply, news,
            source=collection_source,
        )
        snapshot_sha256 = snapshot_doc["snapshot_sha256"]
    if snapshot_doc is not None and snapshot_had_supply is None:
        snapshot_had_supply = bool((snapshot_doc.get("supply") or {}).get("available"))
    if args.save_snapshot:
        if replay_source is not None or snapshot_doc is None:
            print("[warn] replay 실행에서는 --save-snapshot 에 저장할 새 스냅샷이 없어 생략합니다.", file=sys.stderr)
        else:
            if (args.no_news or args.no_supply) and not reused_snapshot:
                print("[warn] --save-snapshot 과 --no-news/--no-supply 를 함께 쓰면 스냅샷에 그 입력(뉴스/수급)이 비어 있습니다.",
                      file=sys.stderr)
            write_snapshot(snapshot_doc, args.save_snapshot)
            print(f"[info] 시장 스냅샷 저장: {args.save_snapshot} snapshot_sha256={snapshot_sha256}")

    # 3) 프롬프트 조립 (replay는 로그 프롬프트를 그대로 사용)
    if replay_source is None:
        system, user = build_prompts(
            universe, quotes, indices, news, now,
            include_news=not args.no_news, supply=supply, include_supply=not args.no_supply,
        )
    hashes["prompt_sha256"] = sha256_text(system + "\n\n" + user)
    hashes["system_prompt_sha256"] = sha256_text(system)

    # V3 벤치마크(2026-12-19): 매 실행의 EW-50(고정 50종목 동일가중) 수익률·지수 등락률을
    # 같은 로그에 저장한다. 채점 시 선택 알파 = arm 수익률 − ew50_return.
    benchmark = ew_benchmark.benchmark_block(quotes, indices, universe)
    bm_fields = ew_benchmark.benchmark_fields(benchmark)

    input_summary = {
        "universe_count": len(universe["stocks"]),
        "quotes_collected": len(quotes),
        "quotes_missing": failed_codes,
        "news_count": len(news),
        "news_channels": sorted({n.get("channel", "?") for n in news}),
        "indices_collected": sorted(indices.keys()),
        "prompt_chars": len(system) + len(user),
        "rules_source": str(RULES_PATH.relative_to(RESEARCH_DIR.parent)),
        "no_news": bool(args.no_news),
        # 논문 V2 입력 조건 — 가집계 포함 여부/커버리지 (2026-12-12)
        "no_supply": bool(args.no_supply),
        "supply_ablated": bool(args.no_supply),
        "supply_data_included": bool(supply.get("available")),
        "supply_coverage": supply.get("coverage", 0),
        "supply_slot": supply.get("slot", ""),
        "supply_reason": supply.get("reason"),
        # 동결 스냅샷 재사용 여부 (2026-12-28)
        "reused_snapshot": bool(reused_snapshot),
        "snapshot_sha256": snapshot_sha256,
        "snapshot_had_supply": snapshot_had_supply,
        "snapshot_file": str(args.snapshot_file) if args.snapshot_file else None,
        # --no-news(순수 수치 조건)에도 가집계는 "수치" 데이터라 포함한다(뉴스만 제외).
        # --no-supply 는 수급 섹션 자체를 프롬프트에서 뺀다(Arm 1-NoSupply).
        "supply_policy": "no-news arm에도 가집계 수급은 수치 데이터로 포함(뉴스만 제외)",
    }

    if args.print_prompt:
        print("=" * 78)
        print("[SYSTEM PROMPT]")
        print(system)
        print("-" * 78)
        print("[USER PROMPT]")
        print(user)
        print("=" * 78)

    # 4) dry-run: API 호출 없이 preview만 남긴다(연구 로그는 오염시키지 않음)
    if args.dry_run:
        preview = {
            **base_record(now, universe, hashes, arm=arm_label, snapshot_sha256=snapshot_sha256,
                          reused_snapshot=reused_snapshot, executed_at=executed_at,
                          supply_ablated=bool(args.no_supply), snapshot_had_supply=snapshot_had_supply),
            "dry_run": True,
            "endpoint": base_url.rstrip("/") + "/chat/completions",
            "input_summary": input_summary,
            "indices": indices,
            "quotes": quotes,
            "news": news,
            "benchmark": benchmark,
            **bm_fields,
            "supply": supply,   # 장중 가집계(잠정 수급) 원본 — 미제공 시 available=False와 사유
            "regime": ew_benchmark.regime_snapshot(quotes, indices, supply, None),
            "determinism": {
                "temperature_requested": TEMPERATURE,
                "seed_requested": SEED,
                "temperature_sent": TEMPERATURE,
                "seed_sent": SEED,
                "seed_supported": None,
                "note": "dry-run: 실제 전송 전 요청값만 기록",
            },
            "request_preview": {
                "model": MODEL_ID,
                "temperature": TEMPERATURE,
                "seed": SEED,
                "max_completion_tokens": MAX_OUTPUT_TOKENS,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
            },
            "system_prompt": system,
            "user_prompt": user,
            "note": "API 호출 없음 — 연구 로그(openai_gpt54mini_log.jsonl)에는 기록하지 않습니다.",
        }
        args.preview_path.parent.mkdir(parents=True, exist_ok=True)
        args.preview_path.write_text(json.dumps(preview, ensure_ascii=False, indent=2), encoding="utf-8")
        print("[dry-run] 프롬프트 조립 완료 — API 호출·로그 append 없음")
        print(f"[dry-run] preview: {args.preview_path}")
        print(f"[dry-run] snapshot_sha256={str(snapshot_sha256)[:16]}… reused_snapshot={reused_snapshot} "
              f"arm={arm_label}")
        print(f"[dry-run] prompt_sha256={hashes['prompt_sha256'][:16]}…  quotes={len(quotes)} news={len(news)}")
        if api_key:
            print("[dry-run] OPENAI_API_KEY 가 설정되어 있지만 dry-run 이므로 호출하지 않았습니다.")
        else:
            print("[dry-run] OPENAI_API_KEY 없음 — 키를 등록하면 같은 명령에서 --dry-run 만 빼고 실행하면 됩니다.")
        return 0

    # 5) API 호출 (키는 0) 단계에서 미리 확인함)
    print(f"[info] OpenAI 호출: model={MODEL_ID} temperature={TEMPERATURE} seed={SEED} "
          f"endpoint={base_url}/chat/completions")
    call = call_openai(system, user, api_key, base_url=base_url, timeout=args.timeout)
    effective = call.get("effective_payload") or {}
    record = {
        **base_record(now, universe, hashes, arm=arm_label, snapshot_sha256=snapshot_sha256,
                      reused_snapshot=reused_snapshot, executed_at=executed_at,
                      supply_ablated=bool(args.no_supply), snapshot_had_supply=snapshot_had_supply),
        "dry_run": False,
        "endpoint": base_url.rstrip("/") + "/chat/completions",
        "input_summary": input_summary,
        "indices": indices,
        "quotes": queries_compact(quotes, universe),
        "news": news,
        # V3 벤치마크(2026-12-19): EW-50 동일가중 수익률·지수 등락률 (선택 알파 기준)
        "benchmark": benchmark,
        **bm_fields,
        # ── 장중 외인·기관 가집계(잠정 수급) — V2 입력 조건 (2026-12-12)
        # 원자료(종목별 수량)와 수집 메타데이터를 분리해 남긴다. 로컬 LLM 재주입은 이 로그의
        # system/user 프롬프트를 그대로 쓰므로 별도 작업 없이 **같은 가집계 입력**을 받는다.
        "supply": supply.get("stocks") or {},
        "supply_data": {
            "included": bool(supply.get("available")),
            "source": "KIS HHPTJ04160200 (장중 추정가집계, 잠정치)",
            "slot": supply.get("slot"),
            "coverage": supply.get("coverage", 0),
            "total": supply.get("total", len(universe["stocks"])),
            "token_source": supply.get("token_source"),
            "reason": supply.get("reason"),
            "errors": (supply.get("errors") or [])[:5],
            "fetched_at_kst": supply.get("fetched_at_kst"),
            "disabled_by_flag": bool(args.no_supply),
            "ablated": bool(args.no_supply),
            "from_snapshot": bool(reused_snapshot),
        },
        # ── 결정론(재현) 파라미터: 요청값과 실제 전송값을 모두 남긴다
        "determinism": {
            "temperature_requested": TEMPERATURE,
            "seed_requested": SEED,
            "temperature_sent": effective.get("temperature"),
            "seed_sent": effective.get("seed"),
            "seed_supported": "seed" in effective,
            "note": "모델이 파라미터를 거부해 생략된 항목은 parameter_adjustments 참조",
        },
        "parameters_effective": {k: v for k, v in effective.items() if k != "messages"},
        "parameter_adjustments": call.get("adjustments", []),
        "http_attempts": call.get("attempts", []),
        "raw_response": call.get("response"),
        "usage": (call.get("response") or {}).get("usage"),
        # ── Deterministic Replay용 전체 입력 원문(당일 50종목 시세요약·뉴스 헤드라인 전문 포함)
        "system_prompt": system,
        "user_prompt": user,
    }

    if not call.get("ok"):
        err = ((call.get("response") or {}).get("error") or {})
        record.update({
            "status": "error",
            "stage": "api",
            "error": f"HTTP {call.get('status_code')}: {str(err.get('message') if isinstance(err, dict) else err)[:500]}",
        })
        append_log(record, args.log_path)
        print(f"[error] API 호출 실패(HTTP {call.get('status_code')}). 로그에 error 레코드를 남겼습니다.", file=sys.stderr)
        return 1

    # 7) 파싱·검증
    response = call.get("response") or {}
    try:
        content = response["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        content = ""
    parsed = None
    parse_error = None
    try:
        parsed = json.loads(content) if content else None
    except json.JSONDecodeError as exc:
        parse_error = str(exc)

    ok, errors, violations = validate_response(parsed, quotes, universe)
    record.update({
        "response_content": content,
        "parsed": parsed,
        "validation": {"ok": ok, "errors": errors, "rule_violations": violations},
        "parse_error": parse_error,
        "status": "ok" if ok else "error",
        "stage": None if ok else "validate",
    })

    picks = (parsed or {}).get("picks") or []
    record["picks_snapshot"] = [
        {
            "rank": p.get("rank"),
            "ticker": p.get("ticker"),
            "name": p.get("name"),
            "action": p.get("action"),
            "confidence": p.get("confidence"),
            "rationale": p.get("rationale"),
            "risk": p.get("risk"),
            "price_at_recommendation": (quotes.get(str(p.get("ticker"))) or {}).get("price"),
            "day_change_pct_at_recommendation": (quotes.get(str(p.get("ticker"))) or {}).get("change_pct"),
            "market_status": (quotes.get(str(p.get("ticker"))) or {}).get("market_status"),
            "recommended_at_kst": now.isoformat(timespec="seconds"),
        }
        for p in picks
        if isinstance(p, dict)
    ]
    # 원자료 레짐 지표 (사후 분석용): 시장 폭·수급 합계·확신도 분포
    record["regime"] = ew_benchmark.regime_snapshot(quotes, indices, supply, record["picks_snapshot"])

    # Deterministic Replay 결과 기록 (같은 입력 재주입 → 같은 출력인가)
    if replay_source is not None:
        previous = [(p.get("ticker"), p.get("action"))
                    for p in ((replay_source.get("parsed") or {}).get("picks") or []) if isinstance(p, dict)]
        current = [(p.get("ticker"), p.get("action")) for p in picks if isinstance(p, dict)]
        record["replay"] = {
            "of_run_id": replay_source["run_id"],
            "same_prompt_sha256": (replay_source.get("hashes") or {}).get("prompt_sha256")
            == hashes.get("prompt_sha256"),
            "identical_picks_in_order": previous == current,
            "previous_picks": previous,
            "replay_picks": current,
            "note": "temperature=0.0(+seed) 고정 조건에서 동일 입력 재주입 시 동일 출력 재현 여부",
        }
    append_log(record, args.log_path)

    if ok:
        print(f"[ok] 5종목 추천 기록 완료 → {args.log_path}")
        for p in record["picks_snapshot"]:
            print(f"  {p['rank']}. [{p['action']}] {p['name']}({p['ticker']}) "
                  f"{p['price_at_recommendation']} / {p['day_change_pct_at_recommendation']}%")
        if violations:
            print(f"[warn] 규칙 위반 {len(violations)}건: {violations}")
        return 0

    print(f"[error] 응답 검증 실패: {errors or parse_error}", file=sys.stderr)
    return 1


def queries_compact(quotes: dict, universe: dict) -> dict:
    """로그 크기 절감용 50종목 스냅샷(전 필드 유지, 코드 키)."""
    out = {}
    for stock in universe["stocks"]:
        q = quotes.get(stock["ticker"])
        if q:
            out[stock["ticker"]] = q
    return out


if __name__ == "__main__":
    sys.exit(main())
