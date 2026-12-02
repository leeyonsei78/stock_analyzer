#!/usr/bin/env python3
"""고정 API 실험 트랙(Treatment 1: LLM-Fixed-API, model=gpt-5.4-mini) 1회 실행 스크립트.

무엇을 하는가
  1) `universe_50.json`(Track B 고정 50종목)과 KOSPI/KOSDAQ 지수를 네이버 증권 API로 수집
  2) 네이버 종목 뉴스 + RSS(한국경제 증권/연합뉴스 경제)에서 당일 증시 헤드라인 수집
  3) `prompts/v2-alpha-filter.md`(동결 규칙)를 그대로 포함한 고정 프롬프트 조립
  4) OpenAI Chat Completions(`model="gpt-5.4-mini"`, `response_format={"type": "json_object"}`) 1회 호출
  5) 응답 원문·파라미터·입력 요약을 `data/openai_gpt54mini_log.jsonl`에 1줄 append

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
from datetime import datetime, timedelta, timezone
from pathlib import Path

# ---------------------------------------------------------------- 고정 상수 (동결)
MODEL_ID = "gpt-5.4-mini"          # Treatment 1 모델 ID — 변경 금지(동결)
TEMPERATURE = 0.0                  # 결정론 고정 — 변경 금지(동결)
SEED = 42                          # 결정론 고정(지원 시 전송, 미지원이면 로그에 명시하고 생략)
MAX_OUTPUT_TOKENS = 2000
PROMPT_VERSION = "v2-alpha-filter"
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


# ---------------------------------------------------------------- 프롬프트 조립
SYSTEM_PROMPT_TEMPLATE = """당신은 한국 주식 리서치 실험의 '고정 API 기준선(Treatment 1: LLM-Fixed-API)' 모델입니다.
당신의 역할은 KOSPI/KOSDAQ 5종목의 1시간 단위 추천이며, 다른 어떤 정보도 쓰지 않습니다.

[입력 사용 범위]
- 아래 '규칙 스냅샷'과 사용자 메시지의 '시장 스냅샷'(고정 50종목 시세·지수·당일 뉴스 헤드라인)만 근거로 판단합니다.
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

USER_PROMPT_TEMPLATE = """[시장 스냅샷] as_of = {as_of} (KST) / 유니버스 = Track B 고정 {count}종목

## 지수
{indices_block}

## 고정 유니버스 시세 (종목코드 오름차순 — 프롬프트 결정성 고정)
{quotes_block}

## 당일 증시 뉴스 헤드라인 (최신 {news_count}건)
{news_block}

## 요청
위 스냅샷만 사용해 5종목을 고르고, 지정된 JSON 스키마로만 답하세요.
- 오늘 시장에서 실제로 매수 우위로 볼 만한 종목을 우선 고르되, 규칙 스냅샷의 추격매수 필터·오전 과열 방어 규칙을 적용하세요.
- 시세는 {as_of} 시점 네이버 증권 값입니다.
"""

USER_PROMPT_TEMPLATE_NO_NEWS = """[시장 스냅샷] as_of = {as_of} (KST) / 유니버스 = Track B 고정 {count}종목 (순수 수치 데이터 조건)

## 지수
{indices_block}

## 고정 유니버스 시세 (종목코드 오름차순 — 프롬프트 결정성 고정)
{quotes_block}

## 요청
위 스냅샷(지수 및 고정 유니버스 시세)만 사용해 5종목을 고르고, 지정된 JSON 스키마로만 답하세요.
- 오늘 시장에서 실제로 매수 우위로 볼 만한 종목을 우선 고르되, 규칙 스냅샷의 추격매수 필터·오전 과열 방어 규칙을 적용하세요.
- 시세는 {as_of} 시점 네이버 증권 값입니다.
"""


def build_prompts(
    universe: dict,
    quotes: dict,
    indices: dict,
    news: list[dict],
    now: datetime,
    include_news: bool = True,
) -> tuple[str, str]:
    rules = RULES_PATH.read_text(encoding="utf-8").strip()
    system = SYSTEM_PROMPT_TEMPLATE.format(prompt_version=PROMPT_VERSION, rules=rules)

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
            news_count=len(news),
            news_block=news_block,
        )
    else:
        user = USER_PROMPT_TEMPLATE_NO_NEWS.format(
            as_of=as_of,
            count=len(universe["stocks"]),
            indices_block=indices_block,
            quotes_block=quotes_block,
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


def base_record(now: datetime, universe: dict, hashes: dict, arm: str = EXPERIMENT_ARM) -> dict:
    run_suffix = "-nonews" if arm == ARM_NONEWS else ""
    return {
        "schema": LOG_SCHEMA,
        "run_id": now.strftime("%Y%m%dT%H%M%S+0900") + "-" + MODEL_ID + run_suffix,
        "experiment_arm": arm,
        "track": TRACK,
        "model": MODEL_ID,
        "prompt_version": PROMPT_VERSION,
        "temperature_requested": TEMPERATURE,
        "seed_requested": SEED,
        "max_output_tokens_requested": MAX_OUTPUT_TOKENS,
        "timestamp_kst": now.isoformat(timespec="seconds"),
        "timestamp_utc": now.astimezone(timezone.utc).isoformat(timespec="seconds"),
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
    parser.add_argument("--timeout", type=float, default=120.0, help="OpenAI 호출 타임아웃(초)")
    args = parser.parse_args(argv)

    arm_label = ARM_NONEWS if args.no_news else EXPERIMENT_ARM
    if args.no_news:
        if args.log_path == DEFAULT_LOG_PATH:
            args.log_path = DEFAULT_NONEWS_LOG_PATH
        if args.preview_path == DEFAULT_PREVIEW_PATH:
            args.preview_path = DEFAULT_NONEWS_PREVIEW_PATH

    now = kst_now()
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

    # 2) 시장 데이터 수집 (또는 replay: 로그에 보존된 동일 입력 재주입)
    replay_source: dict | None = None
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
        print(f"[info] replay: run_id={replay_source['run_id']} 프롬프트 재주입(수집 생략)")
    elif args.fixture:
        try:
            fixture = json.loads(args.fixture.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            print(f"[error] fixture 읽기 실패: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 2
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
        append_log({**base_record(now, universe, hashes, arm=arm_label), "status": "error", "stage": "collect",
                    "error": "no quotes collected", "failed_codes": failed_codes}, args.log_path)
        return 1

    # 3) 프롬프트 조립 (replay는 로그 프롬프트를 그대로 사용)
    if replay_source is None:
        system, user = build_prompts(universe, quotes, indices, news, now, include_news=not args.no_news)
    hashes["prompt_sha256"] = sha256_text(system + "\n\n" + user)
    hashes["system_prompt_sha256"] = sha256_text(system)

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
            **base_record(now, universe, hashes, arm=arm_label),
            "dry_run": True,
            "endpoint": base_url.rstrip("/") + "/chat/completions",
            "input_summary": input_summary,
            "indices": indices,
            "quotes": quotes,
            "news": news,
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
        **base_record(now, universe, hashes, arm=arm_label),
        "dry_run": False,
        "endpoint": base_url.rstrip("/") + "/chat/completions",
        "input_summary": input_summary,
        "indices": indices,
        "quotes": queries_compact(quotes, universe),
        "news": news,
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
