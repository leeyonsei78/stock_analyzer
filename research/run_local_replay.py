#!/usr/bin/env python3
"""로컬(Open-Weight) LLM 스냅샷 재주입 — Arm 1-L / `T1-Local-OpenWeight` 1회 실행 스크립트.

무엇을 하는가
  1) `data/openai_gpt54mini_log.jsonl`(Arm 1 기록)에서 **당시 실제 전송한 system/user 프롬프트 전문**을
     그대로 읽어 온다(수집 없음 → look-ahead bias 원천 차단).
  2) 그 프롬프트를 집 PC의 OpenAI 호환 로컬 엔드포인트(Ollama 등)에 **바이트 단위로 동일하게** 재주입한다.
  3) 응답을 `run_openai_experiment.py`와 **같은 규칙**으로 검증(5종목, 유니버스 내, 매수(분할)/관망, +4% 추격매수 필터)한다.
  4) 결과를 `data/local_llm_log.jsonl`에 1줄 append 누적한다. 이미 `(source_run_id, model)` 조합으로 기록된
     스냅샷은 자동으로 건너뛰므로, 매일이든 주 1회(토요일 일괄)든 몇 번을 실행해도 같은 스냅샷을 두 번 세지 않는다.

왜 공정한 비교인가
  - 프롬프트는 Arm 1이 실제로 전송한 원문을 재사용하고 `prompt_sha256`이 일치하는지 기록한다.
  - temperature=0.0, seed=42, max_tokens=2000, response_format(선택) 등 파라미터를 고정하고 요청/전송값을 남긴다.
  - 로컬 모델이 코드펜스·설명문을 섞어도 JSON만 뽑아내되, 파싱 방식(`parse_strategy`)과 실패(`parse_error`)를
     숨기지 않고 그대로 기록한다(형식 실패와 선택 실패를 구분해 분석할 수 있게).

사용법
  # 0) 서버·모델 확인 (Ollama가 떠 있는지, 어떤 모델이 설치됐는지)
  python research/run_local_replay.py --list-models

  # 1) 무엇이 실행될지 미리 보기 (네트워크 호출 없음)
  python research/run_local_replay.py --dry-run

  # 2) 오늘 저녁 실행 — 미실행 스냅샷 전부, 끝나면 자동 커밋·푸시
  python research/run_local_replay.py --date 2026-12-01 --git-push

  # 2-1) 출력 뼈대(JSON Schema: market_view + picks 5개)를 서버에서 강제 (권장)
  python research/run_local_replay.py --json-schema --git-push

  # 3) 모델 지정(권장: 처음 한 번은 명시)
  python research/run_local_replay.py --model qwen2.5:14b --limit 1

  # 4) 특정 스냅샷만 강제 재실행(이미 기록된 것도 다시)
  python research/run_local_replay.py --only-run-id 20261201T140111+0900-gpt-5.4-mini --force

종료 코드
  0  정상 (실행 대상 없음·dry-run 포함)
  1  실행 실패 (서버 연결 불가, API 오류 등 — 실패한 스냅샷은 기록하지 않으므로 다음 실행에서 재시도됨)
  2  사용법/설정 오류 (파일 없음, 모델 미설치, 컨텍스트 부족 등)
  3  로그는 저장했지만 git push 실패 (기록은 남아 있음)

외부 패키지 의존 없음(Python 3.9+ 표준 라이브러리만). 규칙 검증·해시·수집 유틸은
`run_openai_experiment.py`를 그대로 import 해서 쓴다(규칙이 두 곳에서 갈라지지 않게).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

RESEARCH_DIR = Path(__file__).resolve().parent
REPO_ROOT = RESEARCH_DIR.parent
if str(RESEARCH_DIR) not in sys.path:
    sys.path.insert(0, str(RESEARCH_DIR))

import run_openai_experiment as t1  # noqa: E402  (규칙·검증·해시 유틸 재사용)

# V3 공통 필드 유틸리티 (2026-12-19): 정시 슬롯 ID · EW-50 벤치마크
from slot_utils import slot_fields as _slot_fields, parse_ts as _parse_ts  # noqa: E402
import ew_benchmark  # noqa: E402

# ---------------------------------------------------------------- 고정 상수
SCHEMA = "local_llm_replay/1"
EXPERIMENT_ARM = "T1-Local-OpenWeight"
TRACK = "B-Fixed50"
DEFAULT_BASE_URL = "http://localhost:11434/v1"
DEFAULT_API_KEY = "ollama"
DEFAULT_MODEL = "qwen2.5:14b"          # 논문 트랙 기준 14B. 6GB VRAM에서는 CPU 분담으로 느리게 동작
DEFAULT_TEMPERATURE = 0.0
DEFAULT_SEED = 42
DEFAULT_MAX_TOKENS = 2000
DEFAULT_TIMEOUT = 600.0                # 14B가 CPU로 돌면 1건에 수 분 걸릴 수 있다
DEFAULT_RETRIES = 2
PROMPT_TOKENS_PER_CHAR = 1.5           # 한국어 프롬프트 보수 추정치(실측 8,341자 ≈ 4,977토큰 → 1.68자/토큰)
CONTEXT_SAFETY_RATIO = 1.05             # 프롬프트 추정 토큰 × 1.05 보다 컨텍스트가 작으면 중단

DEFAULT_SOURCE_LOG = RESEARCH_DIR / "data" / "openai_gpt54mini_log.jsonl"
DEFAULT_LOCAL_LOG = RESEARCH_DIR / "data" / "local_llm_log.jsonl"
DEFAULT_NONEWS_SOURCE_LOG = RESEARCH_DIR / "data" / "openai_gpt54mini_nonews_log.jsonl"
DEFAULT_NONEWS_LOCAL_LOG = RESEARCH_DIR / "data" / "local_llm_nonews_log.jsonl"

# 400 응답에서 "이 파라미터는 지원 안 함"을 알려주는 문구들(OpenAI·Ollama·vLLM·LM Studio 공통 대응)
_PARAM_PATTERNS = (
    r"Unsupported parameter[: ]+['\"]?([A-Za-z_]+)",
    r"Unrecognized request argument(?: supplied)?[: ]+['\"]?([A-Za-z_]+)",
    r"Unknown parameter[: ]+['\"]?([A-Za-z_]+)",
    r"unsupported_value[^\n]*parameter[: ]+['\"]?([A-Za-z_]+)",
    r"unknown field[^\n]*['\"]([A-Za-z_]+)['\"]",
    r"invalid option[^\n]*['\"]([A-Za-z_]+)['\"]",
)

# 여러 서버가 토큰 상한을 다르게 부르므로, 거부되면 이름만 바꿔 보존한다.
_TOKEN_LIMIT_KEYS = ("max_tokens", "max_completion_tokens")

# 서버가 스키마 강제를 거부할 때 오류 문구에 찍히는 파라미터 이름들
_RESPONSE_FORMAT_PARAM_NAMES = ("response_format", "json_schema", "schema", "format")

# ---------------------------------------------------------------- 출력 뼈대(JSON Schema)
# 프롬프트의 `[출력 스키마]`와 1:1로 맞춘 스키마.
# 프롬프트 본문은 바이트 단위로 그대로 두고, 모델이 뱉는 JSON의 **뼈대만** 서버에서 강제한다.
# (json_object 모드로는 "아무 JSON"이 허용돼 qwen2.5:14b가 selected_stocks/종목들 같은 키를 만들었다.)
PICKS_SCHEMA_NAME = "stock_picks"
PICKS_JSON_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "market_view": {"type": "string"},
        "picks": {
            "type": "array",
            "minItems": t1.TOP_N,
            "maxItems": t1.TOP_N,
            "items": {
                "type": "object",
                "properties": {
                    "rank": {"type": "integer", "minimum": 1, "maximum": t1.TOP_N},
                    "ticker": {"type": "string"},
                    "name": {"type": "string"},
                    "action": {"type": "string", "enum": list(t1.VALID_ACTIONS)},
                    "confidence": {"type": "number", "minimum": 0.0, "maximum": 1.0},
                    "rationale": {"type": "string"},
                    "risk": {"type": "string"},
                },
                "required": ["rank", "ticker", "name", "action", "confidence", "rationale", "risk"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["market_view", "picks"],
    "additionalProperties": False,
}


# ---------------------------------------------------------------- 파일 입출력
def load_source_snapshots(
    path: Path = DEFAULT_SOURCE_LOG,
    date: str | None = None,
    run_id: str | None = None,
) -> list[dict]:
    """Arm 1 로그에서 '재주입 가능한' 스냅샷만 시간순으로 꺼낸다.

    조건: status == "ok"(API 호출 자체가 성공) + system_prompt/user_prompt 전문 보존.
    """
    if not path.exists():
        raise FileNotFoundError(f"Arm 1 로그가 없습니다: {path}")
    records: list[dict] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if rec.get("status") != "ok":
            continue
        if not rec.get("system_prompt") or not rec.get("user_prompt"):
            continue
        if not rec.get("run_id"):
            continue
        if date and not str(rec.get("timestamp_kst") or "").startswith(date):
            continue
        if run_id and rec.get("run_id") != run_id:
            continue
        records.append(rec)
    records.sort(key=lambda r: str(r.get("timestamp_kst") or ""))
    return records


def load_done_keys(path: Path = DEFAULT_LOCAL_LOG) -> set[tuple[str, str]]:
    """이미 실행된 `(source_run_id, model)` 조합."""
    done: set[tuple[str, str]] = set()
    if not path.exists():
        return done
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        sid, model = rec.get("source_run_id"), rec.get("model")
        if sid and model:
            done.add((str(sid), str(model)))
    return done


def count_records(path: Path) -> int:
    if not path.exists():
        return 0
    return sum(1 for line in path.read_text(encoding="utf-8").splitlines() if line.strip())


# ---------------------------------------------------------------- JSON 추출(로컬 모델 대응)
def _balanced_objects(text: str):
    """문자열 리터럴 안의 중괄호를 무시하면서 최상위 `{...}` 블록을 순서대로 yield."""
    depth = 0
    in_str = False
    esc = False
    start: int | None = None
    for i, ch in enumerate(text):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            if depth == 0:
                start = i
            depth += 1
        elif ch == "}":
            if depth > 0:
                depth -= 1
                if depth == 0 and start is not None:
                    yield text[start : i + 1]
                    start = None


def _close_json(prefix: str) -> str | None:
    """잘린 JSON 조각의 열린 문자열·괄호를 닫아 본다(성공 여부는 호출자가 검사)."""
    stack: list[str] = []
    in_str = False
    esc = False
    for ch in prefix:
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            stack.append("}")
        elif ch == "[":
            stack.append("]")
        elif ch in "}]":
            if stack:
                stack.pop()
    out = prefix + ('"' if in_str else "")
    return out + "".join(reversed(stack))


def repair_truncated_json(text: str) -> str | None:
    """max_tokens로 잘린 응답을 최대한 살려 유효한 JSON 문자열로 만든다(불가능하면 None)."""
    trimmed = text
    for _ in range(6):
        candidate = _close_json(trimmed)
        if candidate is None:
            return None
        try:
            json.loads(candidate)
            return candidate
        except json.JSONDecodeError:
            pass
        # 잘린 꼬리(불완전 키/콤마/콜론) 제거 후 다시 시도
        new = re.sub(r'[,\s]*"[^"]*"\s*:?\s*$', "", trimmed.rstrip())
        if new == trimmed:
            new = trimmed.rstrip().rstrip(",").rstrip()
        if new in ("", trimmed):
            return None
        trimmed = new
    return None


def _has_picks(obj: dict | list) -> bool:
    """객체에 추천 목록 키가 존재하는지 확인(한국어·영문 동의어 포함)."""
    if isinstance(obj, list):
        return True
    if not isinstance(obj, dict):
        return False
    keys = (
        "picks", "종목", "추천종목", "선정종목", "추천", "recommendations",
        "stocks", "selected_stocks", "top_picks", "top5", "items", "results", "Picks"
    )
    return any(k in obj for k in keys)


# 유니버스 50종목의 영문 별칭 — 로컬 LLM이 `name`·`ticker` 자리에 영문 상호를 넣는 경우를
# 종목코드로 되돌리기 위한 보조 사전. 키는 `_clean_key()` 기준(공백·구두점 제거, 대문자)이며
# 실제 유니버스에 있는 코드만 매칭한다(없는 코드는 무시).
EN_NAME_ALIASES: dict[str, str] = {
    "SAMSUNGELECTRONICS": "005930",
    "SAMSUNGELECTRONIC": "005930",
    "SAMSUNGELEC": "005930",
    "SAMSUNGELECTRONICSCOLTD": "005930",
    "SKHYNIX": "000660",
    "NAVER": "035420",
    "NAVERCORP": "035420",
    "LGCHEM": "051910",
    "LGCHEMICAL": "051910",
    "HYUNDAIMOTOR": "005380",
    "HYUNDAI": "005380",
    "HYUNDAIMOTORS": "005380",
    "SAMSUNGBIOLOGICS": "207940",
    "SAMSUNGBIOLOGICSCOLTD": "207940",
    "KBFINANCIAL": "105560",
    "KBFINANCIALGROUP": "105560",
    "POSCOHOLDINGS": "005490",
    "POSCO": "005490",
    "HANWHAAEROSPACE": "012450",
    "HANWHAAEROSPACECOLTD": "012450",
    "KAKAO": "035720",
    "KAKAOCORP": "035720",
    "HDKOREASHIPBUILDING": "009540",
    "HDSHIPBUILDING": "009540",
    "HDKSOE": "009540",
    "DOOSANENERBILITY": "034020",
    "WURITECHNOLOGYINVESTMENT": "041190",
    "WOORITECHNOLOGYINVESTMENT": "041190",
    "RAINBOWROBOTICS": "277810",
    "KAKAOPAY": "377300",
    "KAKAOPAYCORP": "377300",
    "KODEXGOLD": "132030",
    "SKTELECOM": "017670",
    "SKTELECOMCOLTD": "017670",
    "SOIL": "010950",
    "SOILCORP": "010950",
    "AMOREPACIFIC": "090430",
    "AMOREPACIFICCORP": "090430",
    "HYBE": "352820",
    "HYBECOLTD": "352820",
    "KIA": "000270",
    "KIACORP": "000270",
    "HYUNDAIMOBIS": "012330",
    "SAMSUNGSDI": "006400",
    "LGENERGYSOLUTION": "373220",
    "LGES": "373220",
    "ECOPROBM": "247540",
    "ECOPROBMCOLTD": "247540",
    "SAMSUNGELECTROMECHANICS": "009150",
    "SAMSUNGFINEMECHANICS": "009150",
    "HANMISEMICONDUCTOR": "042700",
    "LEENOINDUSTRIAL": "058470",
    "ISUPETASYS": "007660",
    "LGELECTRONICS": "066570",
    "LGELECTRONIC": "066570",
    "LGELECTRONICSCOLTD": "066570",
    "LGINNOTEK": "011070",
    "SKSQUARE": "402340",
    "SKSQUARECOLTD": "402340",
    "KRAFTON": "259960",
    "CELLTRION": "068270",
    "ALTEOGEN": "196170",
    "SHINHANFINANCIAL": "055550",
    "SHINHANFINANCIALGROUP": "055550",
    "SHINHAN": "055550",
    "HANAFINANCIAL": "086790",
    "HANAFINANCIALGROUP": "086790",
    "MERITZFINANCIAL": "138040",
    "MERITZFINANCIALGROUP": "138040",
    "SAMSUNGLIFE": "032830",
    "SAMSUNGLIFEINSURANCE": "032830",
    "MIRAEASSETSECURITIES": "006800",
    "MIRAEASSET": "006800",
    "SAMSUNGCANDT": "028260",
    "SAMSUNGCANDTCORP": "028260",
    "KOREAZINC": "010130",
    "SKINNOVATION": "096770",
    "HDHYUNDAIHEAVY": "329180",
    "HDHYUNDAIHEAVYINDUSTRIES": "329180",
    "HANWHAOCEAN": "042660",
    "HYUNDAIROTEM": "064350",
    "LIGDEFENSEANDAEROSPACE": "079550",
    "LIGDEFENSEAEROSPACE": "079550",
    "HYOSUNGHEAVYINDUSTRIES": "298040",
    "LSELECTRIC": "010120",
    "HDHYUNDAIELECTRIC": "267260",
}

# 6자리 종목코드 — 'SK텔레콤(017670)', '삼성전자 005930' 처럼 이름에 섞여 나오는 경우를 뽑아낸다.
_SIX_DIGIT_CODE = re.compile(r"(?<!\d)(\d{6})(?!\d)")
# 종목명 뒤에 붙는 법인격 표기 (매칭 전에 떼어 낸다)
_NAME_SUFFIXES = (
    "COLTD", "COLIMITED", "LIMITED", "LTD", "INCORPORATED", "INC",
    "CORPORATION", "CORP", "COMPANY", "PLC", "CO",
)
_KOREAN_NOISE = ("주식회사", "(주)", "㈜")


def _clean_key(value: object) -> str:
    """매칭용 키: 따옴표·공백·법인격 표기를 제거하고 대문자로. 괄호는 남긴다."""
    s = str(value or "").strip().strip("'\"`“”‘’[]")
    s = s.replace("\u00a0", " ")
    for noise in _KOREAN_NOISE:
        s = s.replace(noise, "")
    return s.replace(" ", "").upper()


def _compress_key(value: object) -> str:
    """매칭용 키: `_clean_key()` 에서 영숫자·한글만 남긴다(S-Oil → SOIL, 삼성전자(주) → 삼성전자)."""
    return re.sub(r"[^0-9A-Z가-힣]", "", _clean_key(value))


def _match_universe_stock(raw: object, code_to_stock: dict, name_lookup: dict) -> dict | None:
    """문자열 하나(코드/종목명/영문 별칭/이름+코드 혼합)를 유니버스 종목으로 해석한다.

    유니버스에 실제로 있는 종목만 돌려주고, 없으면 None (가짜 코드·미등록 종목은 그대로 남겨
    `validate_response` 가 걸러내게 한다).
    """
    text = str(raw if raw is not None else "").strip()
    if not text:
        return None
    # (1) 6자리 코드 그대로
    if text in code_to_stock:
        return code_to_stock[text]
    # (2) 문자열 안에 섞인 6자리 코드 — 'SK텔레콤(017670)', '017670 SK텔레콤'
    for found in _SIX_DIGIT_CODE.finditer(text):
        if found.group(1) in code_to_stock:
            return code_to_stock[found.group(1)]
    # (3) 종목명·영문 별칭 (괄호 부가설명 제거본 → 원문 순서로 시도)
    without_parens = re.sub(r"[([{].*?[)\]}]", "", text)
    keys: list[str] = []
    for base in (text, without_parens):
        for key in (_clean_key(base), _compress_key(base)):
            if key and key not in keys:
                keys.append(key)
    for key in list(keys):  # 'Samsung Electronics Co., Ltd.' → 'SAMSUNGELECTRONICS'
        for variant in _NAME_SUFFIXES:
            if key.endswith(variant) and len(key) > len(variant) + 1:
                stripped = key[: -len(variant)]
                if stripped not in keys:
                    keys.append(stripped)
    for key in keys:
        if key in name_lookup:
            return name_lookup[key]
    return None


def normalize_parsed_picks(parsed: dict | None, universe: dict, quotes: dict) -> dict | None:
    """로컬 LLM이 한국어 키('종목', '종목명', '비고')나 비표준 스키마로 출력했을 때
    표준 스키마(picks[i].ticker, name, action, rationale)로 변환해 채워 넣는다."""
    if not isinstance(parsed, dict):
        if isinstance(parsed, list):
            parsed = {"picks": parsed}
        else:
            return parsed

    # 1) picks 배열 찾기 (한국어/영문 동의어 매핑 및 래핑 해제)
    candidate_keys = (
        "picks", "종목", "추천종목", "선정종목", "추천", "recommendations",
        "stocks", "selected_stocks", "top_picks", "top5", "items", "results", "Picks"
    )
    if "picks" not in parsed or not isinstance(parsed["picks"], list):
        for k in candidate_keys:
            if k in parsed and isinstance(parsed[k], list):
                parsed["picks"] = parsed[k]
                break

    # 중첩 객체(예: {"data": {"picks": [...]}} 또는 {"response": {"종목": [...]}}) 해제
    if "picks" not in parsed or not isinstance(parsed["picks"], list):
        for wrap_key in ("data", "response", "result", "output", "결과", "응답"):
            sub = parsed.get(wrap_key)
            if isinstance(sub, dict):
                for k in candidate_keys:
                    if k in sub and isinstance(sub[k], list):
                        parsed["picks"] = sub[k]
                        if "market_view" not in parsed and "market_view" in sub:
                            parsed["market_view"] = sub["market_view"]
                        break
            if "picks" in parsed and isinstance(parsed["picks"], list):
                break

    picks = parsed.get("picks")
    if not isinstance(picks, list):
        return parsed

    # 2) 유니버스 종목 매핑 테이블 (코드 / 한글·영문 종목명 / 영문 별칭)
    stocks = universe.get("stocks") or []
    code_to_stock: dict[str, dict] = {}
    name_lookup: dict[str, dict] = {}
    for s in stocks:
        code_to_stock[s["ticker"]] = s
        for key in (_clean_key(s.get("name")), _compress_key(s.get("name"))):
            if key:
                name_lookup[key] = s
    for alias, code in EN_NAME_ALIASES.items():
        stock = code_to_stock.get(code)
        if stock is None:  # 유니버스에 없는 코드의 별칭은 무시
            continue
        name_lookup.setdefault(_clean_key(alias), stock)
        name_lookup.setdefault(_compress_key(alias), stock)

    normalized: list[dict] = []
    for pick in picks:
        if not isinstance(pick, dict):
            continue
        p = dict(pick)

        # 코드/이름 정규화
        ticker = str(p.get("ticker") or p.get("code") or p.get("종목코드") or "").strip()
        name = str(p.get("name") or p.get("종목명") or p.get("종목") or "").strip()

        # ticker 자리에 종목명/영문명이 오거나, ticker↔name 이 뒤바뀐 경우까지 유니버스로 되돌린다.
        # 순서: ticker(코드 우선) → name(코드·종목명). 유니버스 밖 값은 손대지 않는다.
        matched = _match_universe_stock(ticker, code_to_stock, name_lookup) or _match_universe_stock(
            name, code_to_stock, name_lookup
        )
        if matched:
            ticker = matched["ticker"]
            name = matched["name"]

        p["ticker"] = ticker
        p["name"] = name

        # 액션 정규화 (매수(분할) / 관망)
        action_raw = str(p.get("action") or p.get("의견") or p.get("매매의견") or p.get("포지션") or "").strip()
        reason = str(
            p.get("rationale") or p.get("reason") or p.get("비고") or p.get("근거") or p.get("설명") or ""
        ).strip()

        if action_raw in ("매수", "BUY", "Buy", "buy", "매수(분할)", "분할매수"):
            action = "매수(분할)"
        elif action_raw in ("관망", "HOLD", "Hold", "hold", "보유", "중립", "Wait", "wait", "매도"):
            action = "관망"
        else:
            # action 필드가 누락된 경우 비고/근거 텍스트 또는 당일 등락률로 합리적 추론
            pct = (quotes.get(ticker) or {}).get("change_pct")
            if any(term in reason for term in ("과열", "주의", "관망", "차익", "눌림", "하락")):
                action = "관망"
            elif pct is not None and pct >= 4.0:
                action = "관망"
            else:
                action = "매수(분할)"

        p["action"] = action
        if not p.get("rationale"):
            p["rationale"] = reason or "-"

        normalized.append(p)

    parsed["picks"] = normalized
    return parsed


def extract_json_object(text: str | None) -> tuple[dict | None, str | None, str | None]:
    """(파싱된 객체, 오류 메시지, 파싱 방식) — 코드펜스·앞뒤 설명·잘린 응답을 모두 견딘다."""
    if text is None:
        return None, "응답 본문(content)이 비어 있습니다", None
    raw = text.strip()
    if not raw:
        return None, "응답 본문(content)이 비어 있습니다", None

    # 1) 그대로 JSON
    try:
        obj = json.loads(raw)
        if isinstance(obj, dict):
            return obj, None, "direct"
        if isinstance(obj, list):
            return {"picks": obj}, None, "direct"
    except json.JSONDecodeError:
        pass

    # 2) ```json ... ``` 코드펜스 (여러 개면 picks/종목이 들어 있는 첫 블록)
    fence_fallback: dict | None = None
    for block in re.findall(r"```(?:json|JSON|Json)?\s*(.*?)```", raw, re.S):
        body = block.strip()
        try:
            obj = json.loads(body)
            if isinstance(obj, list):
                obj = {"picks": obj}
            if isinstance(obj, dict):
                if _has_picks(obj):
                    return obj, None, "code_fence"
                if fence_fallback is None:
                    fence_fallback = obj
                continue
        except json.JSONDecodeError:
            pass
        for candidate in _balanced_objects(body):
            try:
                obj = json.loads(candidate)
            except json.JSONDecodeError:
                continue
            if isinstance(obj, list):
                obj = {"picks": obj}
            if isinstance(obj, dict):
                if _has_picks(obj):
                    return obj, None, "code_fence"
                if fence_fallback is None:
                    fence_fallback = obj
    if fence_fallback is not None:
        return fence_fallback, None, "code_fence"

    # 3) 본문에 섞인 JSON 객체 (문자열 안 중괄호 무시)
    fallback: dict | None = None
    for candidate in _balanced_objects(raw):
        try:
            obj = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, list):
            obj = {"picks": obj}
        if not isinstance(obj, dict):
            continue
        if _has_picks(obj):
            return obj, None, "embedded"
        if fallback is None:
            fallback = obj
    if fallback is not None:
        return fallback, None, "embedded"

    # 4) max_tokens로 잘린 경우 복구 시도
    brace = raw.find("{")
    if brace >= 0:
        repaired = repair_truncated_json(raw[brace:])
        if repaired is not None:
            try:
                obj = json.loads(repaired)
                if isinstance(obj, dict):
                    return obj, None, "repaired_truncated"
            except json.JSONDecodeError:
                pass

    return None, "응답에서 JSON 객체를 찾지 못했습니다", None


# ---------------------------------------------------------------- 로컬 엔드포인트
def _param_name(code: int, body: dict) -> str | None:
    if code not in (400, 422):
        return None
    message = json.dumps(body, ensure_ascii=False)
    for pattern in _PARAM_PATTERNS:
        match = re.search(pattern, message, re.I)
        if match:
            return match.group(1)
    return None


def _strip_param(payload: dict, name: str) -> dict | None:
    out = dict(payload)
    if name in _TOKEN_LIMIT_KEYS:
        limit = out.pop(name, None)
        other = next((k for k in _TOKEN_LIMIT_KEYS if k != name), None)
        if limit is not None and other and other not in out:
            out[other] = limit
    else:
        out.pop(name, None)
    return out if out != payload else None


def build_response_format(*, json_mode: bool = False, json_schema: bool = False) -> dict | None:
    """CLI 플래그에 대응하는 response_format 값(둘 다 없으면 None)."""
    if json_schema:
        return {
            "type": "json_schema",
            "json_schema": {"name": PICKS_SCHEMA_NAME, "strict": True, "schema": PICKS_JSON_SCHEMA},
        }
    if json_mode:
        return {"type": "json_object"}
    return None


def response_format_mode(response_format: dict | None) -> str:
    """로그에 남길 짧은 모드 이름: json_schema / json_object / none."""
    if not response_format:
        return "none"
    kind = str(response_format.get("type") or "").strip().lower()
    return kind or "unknown"


def probe_models(base_url: str, api_key: str, timeout: float = 10.0) -> tuple[bool, list[str], str | None]:
    """GET {base}/models — 서버가 살아 있는지, 어떤 모델이 있는지."""
    url = base_url.rstrip("/") + "/models"
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        return False, [], f"HTTP {exc.code}: {exc.read()[:200].decode('utf-8', 'replace')}"
    except Exception as exc:  # noqa: BLE001 - 연결 실패는 안내 메시지로 바꾼다
        return False, [], f"{type(exc).__name__}: {exc}"
    models = []
    for item in payload.get("data") or payload.get("models") or []:
        if isinstance(item, dict):
            name = item.get("id") or item.get("name") or item.get("model")
            if name:
                models.append(str(name))
        elif isinstance(item, str):
            models.append(item)
    return True, models, None


def _base_name(model: str) -> str:
    return model.split(":", 1)[0].strip().lower()


def model_available(model: str, models: list[str]) -> bool:
    if not models:
        return True  # 서버가 목록을 안 주면 판단하지 않는다
    target = model.strip().lower()
    base = _base_name(model)
    for candidate in models:
        name = str(candidate).strip().lower()
        if name == target:
            return True
        if _base_name(name) == base:
            return True
        if name.startswith(target) or target.startswith(name):
            return True
    return False


def probe_context_window(base_url: str, model: str, timeout: float = 5.0) -> int | None:
    """Ollama 전용 `/api/show`로 모델 컨텍스트 길이 조회(다른 서버면 조용히 None)."""
    root = base_url.rstrip("/")
    if root.endswith("/v1"):
        root = root[: -len("/v1")]
    try:
        req = urllib.request.Request(
            root + "/api/show",
            data=json.dumps({"model": model}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8", "replace"))
    except Exception:  # noqa: BLE001 - Ollama가 아니면 그냥 넘어간다
        return None
    info = payload.get("model_info") or {}
    for key, value in info.items():
        if key.endswith("context_length") and isinstance(value, (int, float)):
            return int(value)
    # parameters 문자열에 num_ctx가 있으면 그 값을 쓴다
    match = re.search(r"num_ctx\s+(\d+)", str(payload.get("parameters") or ""))
    if match:
        return int(match.group(1))
    return None


def call_local(
    system: str,
    user: str,
    *,
    base_url: str,
    model: str,
    api_key: str,
    temperature: float,
    seed: int,
    max_tokens: int,
    timeout: float,
    max_retries: int,
    json_mode: bool = False,
    json_schema: bool = False,
) -> dict:
    """OpenAI 호환 Chat Completions 1회 호출(+파라미터 보정·재시도).

    반환: {ok, status_code, response, effective_payload, adjustments, attempts,
           latency_ms, connection_error, error, response_format_requested,
           response_format_effective, response_format_fallback}

    json_schema=True 면 response_format={"type":"json_schema",...} 를 보내고, 서버가 400/422 로
    거부하면 json_object 로 한 번 낮춰 재시도한다(폴백 사실은 adjustments 와 반환값에 남긴다).
    """
    url = base_url.rstrip("/") + "/chat/completions"
    payload: dict = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": temperature,
        "seed": seed,
        "max_tokens": max_tokens,
        "stream": False,
    }
    requested_format = build_response_format(json_mode=json_mode, json_schema=json_schema)
    if requested_format:
        payload["response_format"] = requested_format

    adjustments: list[dict] = []
    attempts: list[dict] = []
    retries = max_retries
    schema_fallback = False
    started = time.perf_counter()

    for _ in range(12):  # 파라미터 제거 + 재시도 총량 상한
        t0 = time.perf_counter()
        try:
            code, body = t1.http_post_json(url, payload, api_key, timeout=timeout)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            latency = round((time.perf_counter() - t0) * 1000, 1)
            attempts.append({"status": None, "latency_ms": latency, "error": f"{type(exc).__name__}: {exc}"})
            if retries > 0:
                retries -= 1
                wait = 3 + 2 * (max_retries - retries)
                print(f"  [warn] 연결 실패({type(exc).__name__}) — {wait}초 뒤 재시도", file=sys.stderr)
                time.sleep(wait)
                continue
            return {
                "ok": False,
                "status_code": None,
                "response": None,
                "effective_payload": payload,
                "adjustments": adjustments,
                "attempts": attempts,
                "latency_ms": round((time.perf_counter() - started) * 1000, 1),
                "connection_error": True,
                "error": f"{type(exc).__name__}: {exc}",
                "response_format_requested": requested_format,
                "response_format_effective": payload.get("response_format"),
                "response_format_fallback": schema_fallback,
            }
        latency = round((time.perf_counter() - t0) * 1000, 1)
        attempts.append({"status": code, "latency_ms": latency, "params": sorted(payload.keys())})

        if code == 200:
            return {
                "ok": True,
                "status_code": code,
                "response": body,
                "effective_payload": payload,
                "adjustments": adjustments,
                "attempts": attempts,
                "latency_ms": round((time.perf_counter() - started) * 1000, 1),
                "connection_error": False,
                "error": None,
                "response_format_requested": requested_format,
                "response_format_effective": payload.get("response_format"),
                "response_format_fallback": schema_fallback,
            }

        if code in (400, 422):
            name = _param_name(code, body)
            is_schema = response_format_mode(payload.get("response_format")) == "json_schema"
            # 서버가 스키마 강제 자체를 모를 때: 파라미터를 지우지 말고 json_object 로 낮춰 재시도
            if is_schema and (name is None or name in _RESPONSE_FORMAT_PARAM_NAMES):
                reason = json.dumps(body, ensure_ascii=False)[:300]
                adjustments.append({
                    "removed": "response_format:json_schema",
                    "replaced_with": {"type": "json_object"},
                    "reason": reason,
                })
                print("  [warn] 서버가 response_format=json_schema 를 거부 → json_object 로 낮춰 재시도",
                      file=sys.stderr)
                payload = {**payload, "response_format": {"type": "json_object"}}
                schema_fallback = True
                continue
            stripped = _strip_param(payload, name) if name else None
            if stripped is not None:
                adjustments.append({"removed": name, "reason": json.dumps(body, ensure_ascii=False)[:200]})
                print(f"  [warn] 서버가 '{name}' 파라미터를 거부 → 빼고 재시도", file=sys.stderr)
                payload = stripped
                continue

        if code == 429 or code >= 500:
            if retries > 0:
                retries -= 1
                time.sleep(2 + (max_retries - retries))
                continue

        message = body.get("error") if isinstance(body, dict) else body
        if isinstance(message, dict):
            message = message.get("message")
        return {
            "ok": False,
            "status_code": code,
            "response": body,
            "effective_payload": payload,
            "adjustments": adjustments,
            "attempts": attempts,
            "latency_ms": round((time.perf_counter() - started) * 1000, 1),
            "connection_error": False,
            "error": f"HTTP {code}: {str(message)[:500]}",
            "response_format_requested": requested_format,
            "response_format_effective": payload.get("response_format"),
            "response_format_fallback": schema_fallback,
        }

    return {
        "ok": False,
        "status_code": None,
        "response": None,
        "effective_payload": payload,
        "adjustments": adjustments,
        "attempts": attempts,
        "latency_ms": round((time.perf_counter() - started) * 1000, 1),
        "connection_error": False,
        "error": "파라미터 보정/재시도 한도를 모두 소진했습니다",
        "response_format_requested": requested_format,
        "response_format_effective": payload.get("response_format"),
        "response_format_fallback": schema_fallback,
    }


# ---------------------------------------------------------------- 응답 → 로그 레코드
def _content_text(response: dict | None) -> str:
    """choices[0].message.content — 문자열이거나(드물게) 파트 리스트일 수 있다."""
    try:
        content = (response or {})["choices"][0]["message"].get("content")
    except (KeyError, IndexError, TypeError, AttributeError):
        return ""
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, dict):
                parts.append(str(part.get("text") or ""))
            else:
                parts.append(str(part))
        return "".join(parts)
    return "" if content is None else str(content)


def _finish_reason(response: dict | None) -> str | None:
    try:
        return (response or {})["choices"][0].get("finish_reason")
    except (KeyError, IndexError, TypeError, AttributeError):
        return None


def build_record(
    *,
    now: datetime,
    model: str,
    base_url: str,
    source: dict,
    call: dict,
    parsed: dict | None,
    parse_error: str | None,
    parse_strategy: str | None,
    content: str,
    validation: tuple[bool, list[str], list[str]],
    context_window: int | None,
    temperature: float,
    seed: int,
    max_tokens: int,
    response_format: dict | None,
) -> dict:
    ok, errors, violations = validation
    quotes = source.get("quotes") or {}
    response = call.get("response") or {}
    usage = response.get("usage") or {}
    latency_ms = call.get("latency_ms") or 0.0
    completion_tokens = usage.get("completion_tokens") or usage.get("output_tokens")
    tokens_per_sec = None
    if isinstance(completion_tokens, (int, float)) and completion_tokens > 0 and latency_ms > 0:
        tokens_per_sec = round(completion_tokens / (latency_ms / 1000.0), 2)

    status = "ok" if (parsed is not None and ok) else ("parse_error" if parsed is None else "invalid")
    picks = (parsed or {}).get("picks") or []
    picks_snapshot = [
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
            "recommended_at_kst": source.get("timestamp_kst"),
        }
        for p in picks
        if isinstance(p, dict)
    ]

    requested_mode = response_format_mode(response_format)
    effective_mode = response_format_mode((call.get("effective_payload") or {}).get("response_format"))

    # V3 슬롯 ID(2026-12-19): 로컬 재주입은 Arm 1 소스 스냅샷과 **같은 정시 슬롯**이다.
    # source 레코드에 slot_id 가 있으면 상속하고, 없으면 source 타임스탬프에서 파생한다.
    src_dt = _parse_ts(source.get("timestamp_kst")) or now
    src_slot = source.get("slot_id") or _slot_fields(src_dt, "KR_REGULAR")["slot_id"]
    # V3 벤치마크: 소스 스냅샷의 quotes·indices 로 EW-50 수익률을 함께 기록한다.
    benchmark = ew_benchmark.benchmark_block(quotes, source.get("indices") or {}, None)

    record = {
        "schema": SCHEMA,
        "experiment_arm": EXPERIMENT_ARM,
        "track": TRACK,
        "protocol_track": "V3-Baseline",
        # ── V3 공통 슬롯 필드 (source = Arm 1 레코드와 1:1 매칭되는 정시 라운드)
        "slot_id": src_slot,
        "source_slot_id": src_slot,
        "slot_status": source.get("slot_status"),
        "slot_type": source.get("slot_type"),
        # ── V3 벤치마크 (EW-50 동일가중 수익률·지수 등락률)
        "benchmark": benchmark,
        **ew_benchmark.benchmark_fields(benchmark),
        # ── 어떤 스냅샷을, 어떤 모델로 재주입했는가
        "source_run_id": source.get("run_id"),
        "source_timestamp_kst": source.get("timestamp_kst"),
        "source_model": source.get("model"),
        "source_prompt_sha256": (source.get("hashes") or {}).get("prompt_sha256"),
        # ── 입력 조건 승계 (2026-12-12) — 로컬 LLM은 Arm 1이 전송한 프롬프트를 **바이트 그대로**
        # 재주입하므로, 장중 외인·기관 가집계(supply)도 별도 작업 없이 동일하게 받는다.
        # 분석할 때 V1/V2와 "그날 가집계가 있었는지"를 바로 알 수 있게 출처 레코드에서 복사한다.
        "experiment_phase": source.get("experiment_phase"),
        "prompt_template_version": source.get("prompt_template_version"),
        "supply_data_included": (source.get("input_summary") or {}).get("supply_data_included"),
        "supply_data": source.get("supply_data") or {},
        "model": model,
        "model_reported": response.get("model"),
        "base_url": base_url,
        "timestamp_kst": now.isoformat(timespec="seconds"),
        "timestamp_utc": now.astimezone(timezone.utc).isoformat(timespec="seconds"),
        # ── 실행 파라미터(요청값·실제 전송값)
        "parameters_requested": {
            "temperature": temperature,
            "seed": seed,
            "max_tokens": max_tokens,
            "response_format": response_format,
            "stream": False,
        },
        "parameters_effective": {k: v for k, v in (call.get("effective_payload") or {}).items() if k != "messages"},
        "parameter_adjustments": call.get("adjustments") or [],
        # 출력 뼈대 모드: json_schema / json_object / none, 서버가 스키마를 거부하면 "json_schema->json_object"
        "response_format_mode": (
            requested_mode
            if requested_mode == effective_mode
            else f"{requested_mode}->{effective_mode}"
        ),
        "response_format_fallback": bool(call.get("response_format_fallback")),
        "parameters_modified_from_track_default": bool(
            temperature != DEFAULT_TEMPERATURE or seed != DEFAULT_SEED or max_tokens != DEFAULT_MAX_TOKENS
        ),
        "context_window": context_window,
        "prompt_chars": len(source.get("system_prompt") or "") + len(source.get("user_prompt") or ""),
        "prompt_sha256": (source.get("hashes") or {}).get("prompt_sha256"),
        "prompt_sha256_recomputed": t1.sha256_text(
            (source.get("system_prompt") or "") + "\n\n" + (source.get("user_prompt") or "")
        ),
        # ── 응답·성능
        "latency_ms": latency_ms,
        "http_attempts": call.get("attempts") or [],
        "usage": usage,
        "tokens_per_sec": tokens_per_sec,
        "finish_reason": _finish_reason(response),
        "raw_response": response,
        "response_content": content,
        "parse_strategy": parse_strategy,
        "parse_error": parse_error,
        "parsed": parsed,
        "validation": {"ok": ok, "errors": errors, "rule_violations": violations},
        "rule_violations": violations,
        "status": status,
        "picks_snapshot": picks_snapshot,
    }
    #  원자료 레짐 지표 (사후 분석용) — 소스 스냅샷의 quotes·indices·가집계에서 파생
    record["regime"] = ew_benchmark.regime_snapshot(
        quotes, source.get("indices") or {}, source.get("supply") or None, picks_snapshot
    )
    return record


# ---------------------------------------------------------------- git
def _run_git(args: list[str], cwd: Path) -> tuple[int, str]:
    """git 실행(인코딩·미설치 상황을 Traceback 없이 처리)."""
    try:
        proc = subprocess.run(
            ["git", *args], cwd=str(cwd), capture_output=True, text=True,
            encoding="utf-8", errors="replace",
        )
    except FileNotFoundError:
        return 127, "git 실행 파일을 찾을 수 없습니다. Git을 설치한 뒤 다시 시도하세요."
    except Exception as exc:  # noqa: BLE001
        return 1, f"{type(exc).__name__}: {exc}"
    return proc.returncode, (proc.stdout + proc.stderr).strip()


def git_pull(repo_root: Path) -> tuple[bool, str]:
    """저장소를 최신화해 그날 낮에 쌓인 Arm 1 스냅샷을 받아온다."""
    if not (repo_root / ".git").exists():
        return False, f"{repo_root} 가 git 저장소가 아닙니다"
    code, out = _run_git(["pull", "--rebase", "--autostash", "origin", "main"], repo_root)
    return code == 0, out


def git_push_log(log_path: Path, count: int, repo_root: Path) -> tuple[bool, str]:
    """로그 파일만 stage/commit/pull --rebase/push. 실패하면 안내용 문자열을 돌려준다."""
    if not (repo_root / ".git").exists():
        return False, f"{repo_root} 가 git 저장소가 아닙니다"
    try:
        rel = log_path.resolve().relative_to(repo_root.resolve())
    except ValueError:
        return False, f"{log_path} 가 저장소({repo_root}) 밖에 있습니다"

    stamp = datetime.now(tz=t1.kst_now().tzinfo).strftime("%Y-%m-%d %H:%M")
    message = f"data(local-llm): 로컬 LLM 재주입 {count}건 기록 {stamp} KST"

    def run(args: list[str]) -> tuple[int, str]:
        return _run_git(args, repo_root)

    code, out = run(["add", str(rel)])
    if code != 0:
        return False, f"git add 실패: {out}"
    code, diff = run(["diff", "--cached", "--quiet"])
    if code == 0:
        return True, "변경 없음(이미 커밋됨)"
    code, out = run(["commit", "-m", message])
    if code != 0:
        return False, f"git commit 실패: {out}"
    code, out = run(["pull", "--rebase", "--autostash", "origin", "main"])
    if code != 0:
        return False, f"git pull --rebase 실패: {out}"
    code, out = run(["push", "origin", "main"])
    if code != 0:
        return False, f"git push 실패: {out}"
    return True, message


def _push_help(log_path: Path, repo_root: Path, reason: str) -> None:
    try:
        rel = log_path.resolve().relative_to(repo_root.resolve())
    except ValueError:
        rel = log_path
    print(f"[git] 자동 커밋·푸시 실패: {reason}", file=sys.stderr)
    print("  로그는 이미 저장되었습니다. 아래를 직접 실행해 주세요:", file=sys.stderr)
    print(f"    cd {repo_root}", file=sys.stderr)
    print(f"    git add {rel}", file=sys.stderr)
    print('    git commit -m "data(local-llm): 로컬 LLM 재주입 기록"', file=sys.stderr)
    print("    git pull --rebase --autostash origin main", file=sys.stderr)
    print("    git push origin main", file=sys.stderr)


# ---------------------------------------------------------------- 메인
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="로컬 LLM(OpenAI 호환)으로 Arm 1 입력 스냅샷을 그대로 재주입해 누적 기록",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--base-url", default=os.getenv("LOCAL_LLM_BASE_URL", DEFAULT_BASE_URL),
                        help=f"OpenAI 호환 엔드포인트 (기본 {DEFAULT_BASE_URL}, 환경변수 LOCAL_LLM_BASE_URL)")
    parser.add_argument("--api-key", default=os.getenv("LOCAL_LLM_API_KEY", DEFAULT_API_KEY),
                        help=f"API 키 (기본 '{DEFAULT_API_KEY}', 환경변수 LOCAL_LLM_API_KEY)")
    parser.add_argument("--model", default=os.getenv("LOCAL_LLM_MODEL", DEFAULT_MODEL),
                        help=f"모델 ID (기본 {DEFAULT_MODEL}, 환경변수 LOCAL_LLM_MODEL)")
    parser.add_argument("--temperature", type=float, default=DEFAULT_TEMPERATURE,
                        help=f"고정값 {DEFAULT_TEMPERATURE} (바꾸면 로그에 표시됨)")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help=f"고정값 {DEFAULT_SEED}")
    parser.add_argument("--max-tokens", type=int, default=DEFAULT_MAX_TOKENS,
                        help=f"출력 상한 (기본 {DEFAULT_MAX_TOKENS}=Arm 1과 동일)")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT,
                        help=f"1회 호출 타임아웃 초 (기본 {DEFAULT_TIMEOUT:.0f})")
    parser.add_argument("--retries", type=int, default=DEFAULT_RETRIES, help="연결 실패·5xx 재시도 횟수")
    format_group = parser.add_mutually_exclusive_group()
    format_group.add_argument("--json-mode", action="store_true",
                              help="response_format={'type':'json_object'} 전송(서버가 지원할 때)")
    format_group.add_argument("--json-schema", action="store_true",
                              help="response_format={'type':'json_schema'} 로 출력 뼈대(market_view+picks 5개) 강제. "
                                   "프롬프트는 그대로 두고 JSON 키·구조만 고정하며, 서버가 거부하면 json_object 로 자동 폴백"
                                   "(폴백 사실은 로그의 response_format_mode/parameter_adjustments 에 남김)")
    parser.add_argument("--source-log", type=Path, default=None, help="Arm 1 스냅샷 로그")
    parser.add_argument("--log-path", type=Path, default=None, help="로컬 LLM 결과 로그")
    parser.add_argument("--no-news", action="store_true",
                        help="뉴스 제외 Arm 1 로그(openai_gpt54mini_nonews_log.jsonl)만 재주입")
    parser.add_argument("--date", default=None, metavar="YYYY-MM-DD",
                        help="해당 날짜(KST) 스냅샷만 실행")
    parser.add_argument("--only-run-id", default=None, help="특정 source run_id 스냅샷만 실행")
    parser.add_argument("--limit", type=int, default=None, help="이번 실행에서 처리할 최대 건수")
    parser.add_argument("--force", action="store_true", help="이미 기록된 (source_run_id, model)도 다시 실행")
    parser.add_argument("--dry-run", action="store_true", help="실행 대상만 출력(네트워크 호출 없음)")
    parser.add_argument("--list-models", action="store_true", help="서버에 설치된 모델 목록만 출력")
    parser.add_argument("--no-preflight", action="store_true", help="모델 설치·컨텍스트 사전 점검 생략")
    parser.add_argument("--git-push", action="store_true",
                        help="실행 후 로그를 자동 커밋·푸시 (시작 시 git pull 도 수행)")
    parser.add_argument("--git-pull", action="store_true", help="시작 전 origin main 최신화만 수행")
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT, help="git 푸시에 사용할 저장소 루트")

    args = parser.parse_args(argv)

    explicit_paths = (args.source_log is not None) or (args.log_path is not None)
    if args.no_news:
        if args.source_log is None:
            args.source_log = DEFAULT_NONEWS_SOURCE_LOG
        if args.log_path is None:
            args.log_path = DEFAULT_NONEWS_LOCAL_LOG
    else:
        if args.source_log is None:
            args.source_log = DEFAULT_SOURCE_LOG
        if args.log_path is None:
            args.log_path = DEFAULT_LOCAL_LOG

    if args.date:
        try:
            datetime.strptime(args.date, "%Y-%m-%d")
        except ValueError:
            print(f"[error] --date 형식이 잘못되었습니다: {args.date} (예: 2026-12-01)", file=sys.stderr)
            return 2

    if args.list_models:
        ok, models, err = probe_models(args.base_url, args.api_key)
        if not ok:
            print(f"[error] {args.base_url} 에 연결하지 못했습니다: {err}", file=sys.stderr)
            print("  · Ollama가 실행 중인지 확인하세요: `ollama serve` (또는 앱 실행)", file=sys.stderr)
            print("  · Docker/원격 서버라면 --base-url 로 주소를 지정하세요.", file=sys.stderr)
            return 1
        print(f"[models] {args.base_url} — {len(models)}개")
        for name in models:
            mark = "  ← 이번 실행에 사용" if _base_name(name) == _base_name(args.model) else ""
            print(f"  - {name}{mark}")
        if not model_available(args.model, models):
            print(f"[warn] --model '{args.model}' 이 목록에 없습니다. 위 이름 중 하나를 --model 로 지정하세요.",
                  file=sys.stderr)
        return 0

    # 1) 소스 스냅샷 (--git-push/--git-pull 이면 먼저 최신화해 그날 낮 기록을 받아온다)
    if (args.git_push or args.git_pull) and not args.dry_run:
        pulled, message = git_pull(args.repo_root)
        if pulled:
            print(f"[git] 최신화 완료: {message.splitlines()[-1] if message else 'up to date'}")
        else:
            print(f"[git] 최신화 실패(수집된 스냅샷으로 계속 진행): {message}", file=sys.stderr)
    try:
        snapshots = load_source_snapshots(args.source_log, date=args.date, run_id=args.only_run_id)
    except FileNotFoundError as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 2
    if not snapshots:
        hint = f" ({args.date} / {args.only_run_id})" if (args.date or args.only_run_id) else ""
        print(f"[info] 실행할 스냅샷이 없습니다{hint}. Arm 1 기록에 status=ok 레코드가 있는지 확인하세요.")
        return 0

    # 2) 중복 스킵
    done = set() if args.force else load_done_keys(args.log_path)
    pending = [s for s in snapshots if (str(s.get("run_id")), args.model) not in done]
    skipped = len(snapshots) - len(pending)
    if args.limit is not None and args.limit >= 0:
        pending = pending[: args.limit]

    print(f"[info] model={args.model}  endpoint={args.base_url.rstrip('/')}/chat/completions"
          f"  format={response_format_mode(build_response_format(json_mode=args.json_mode, json_schema=args.json_schema))}")
    print(f"[info] 스냅샷 {len(snapshots)}건 / 이미 기록됨 {skipped}건 / 이번 실행 {len(pending)}건"
          + (" (--force)" if args.force else ""))
    for i, snap in enumerate(pending, 1):
        print(f"  {i}) {snap['run_id']}  ({snap.get('timestamp_kst')})")

    if not pending:
        print("[info] 새로 실행할 스냅샷이 없습니다. (--force 로 재실행할 수 있습니다)")
        return 0

    if args.dry_run:
        print("[dry-run] 네트워크 호출·로그 기록 없이 종료합니다.")
        return 0

    # 3) 사전 점검(서버·모델·컨텍스트)
    context_window: int | None = None
    if not args.no_preflight:
        ok, models, err = probe_models(args.base_url, args.api_key)
        if not ok:
            print(f"[error] 로컬 엔드포인트에 연결하지 못했습니다: {args.base_url}\n  {err}", file=sys.stderr)
            print("  · Ollama: 앱을 실행하거나 `ollama serve` 후 다시 시도하세요.", file=sys.stderr)
            print("  · 다른 포트/주소면 --base-url http://localhost:11434/v1 처럼 지정하세요.", file=sys.stderr)
            return 1
        if not model_available(args.model, models):
            print(f"[error] '{args.model}' 모델이 서버에 없습니다. 설치된 모델:", file=sys.stderr)
            for name in models:
                print(f"    - {name}", file=sys.stderr)
            print(f"  · 설치: `ollama pull {args.model}`  또는 설치된 모델을 --model 로 지정", file=sys.stderr)
            return 2
        context_window = probe_context_window(args.base_url, args.model)
        if context_window:
            longest = max(snapshots, key=lambda s: len(s.get("system_prompt") or "") + len(s.get("user_prompt") or ""))
            est = int(
                (len(longest.get("system_prompt") or "") + len(longest.get("user_prompt") or ""))
                / PROMPT_TOKENS_PER_CHAR
            )
            print(f"[info] 모델 컨텍스트 {context_window:,} 토큰 / 프롬프트 추정 {est:,} 토큰")
            if context_window < est * CONTEXT_SAFETY_RATIO:
                print(
                    f"[error] 컨텍스트가 부족합니다. 프롬프트(약 {est:,}토큰)가 잘리면 비교가 무효가 되므로 중단합니다.\n"
                    f"  · Ollama 컨텍스트를 늘리세요(기본 4,096):\n"
                    f"      Windows PowerShell: setx OLLAMA_CONTEXT_LENGTH 8192  → Ollama 완전 종료 후 재시작\n"
                    f"      macOS/Linux:        export OLLAMA_CONTEXT_LENGTH=8192  → `ollama serve` 재시작\n"
                    f"  · 점검을 건너뛰려면 --no-preflight (권장하지 않음)",
                    file=sys.stderr,
                )
                return 2

    # 4) 순차 실행
    written = 0
    tally = {"ok": 0, "invalid": 0, "parse_error": 0}
    violations_total = 0
    latencies: list[float] = []
    failed: list[tuple[str, str]] = []
    try:
        universe = t1.load_universe()
    except Exception as exc:  # noqa: BLE001
        print(f"[error] universe_50.json 을 읽지 못했습니다: {exc}", file=sys.stderr)
        return 2

    for i, snap in enumerate(pending, 1):
        sid = str(snap["run_id"])
        system = snap["system_prompt"]
        user = snap["user_prompt"]
        quotes = snap.get("quotes") or {}

        print(f"\n[{i}/{len(pending)}] {sid} 재주입 시작 (프롬프트 {len(system) + len(user):,}자)")
        call = call_local(
            system,
            user,
            base_url=args.base_url,
            model=args.model,
            api_key=args.api_key,
            temperature=args.temperature,
            seed=args.seed,
            max_tokens=args.max_tokens,
            timeout=args.timeout,
            max_retries=args.retries,
            json_mode=args.json_mode,
            json_schema=args.json_schema,
        )

        if not call.get("ok"):
            failed.append((sid, str(call.get("error"))))
            print(f"  [error] {call.get('error')} — 이 스냅샷은 기록하지 않습니다(다음 실행에서 재시도).", file=sys.stderr)
            if call.get("connection_error"):
                print("  [중지] 서버 연결이 끊겨 남은 스냅샷을 건너뜁니다.", file=sys.stderr)
                break
            continue

        content = _content_text(call.get("response"))
        parsed, parse_error, parse_strategy = extract_json_object(content)
        if parsed is not None:
            parsed = normalize_parsed_picks(parsed, universe, quotes)
        validation = t1.validate_response(parsed, quotes, universe)
        record = build_record(
            now=t1.kst_now(),
            model=args.model,
            base_url=args.base_url,
            source=snap,
            call=call,
            parsed=parsed,
            parse_error=parse_error,
            parse_strategy=parse_strategy,
            content=content,
            validation=validation,
            context_window=context_window,
            temperature=args.temperature,
            seed=args.seed,
            max_tokens=args.max_tokens,
            response_format=build_response_format(json_mode=args.json_mode, json_schema=args.json_schema),
        )
        t1.append_log(record, args.log_path)
        written += 1
        tally[record["status"]] += 1
        violations_total += len(record["rule_violations"])
        latencies.append(record["latency_ms"])

        picks_txt = ", ".join(
            f"{p.get('name') or p.get('ticker')}({p.get('action')})" for p in record["picks_snapshot"]
        )
        print(
            f"  [{record['status']}] {record['latency_ms'] / 1000:.1f}s "
            f"파싱={parse_strategy or '-'} 픽={len(record['picks_snapshot'])} 규칙위반={len(record['rule_violations'])}"
        )
        if picks_txt:
            print(f"    {picks_txt}")
        if record["parse_error"]:
            print(f"    parse_error: {record['parse_error']}")
        if record["validation"]["errors"]:
            print(f"    errors: {record['validation']['errors']}")
        if record["rule_violations"]:
            print(f"    rule_violations: {record['rule_violations']}")

    # 5) 요약
    print("\n" + "=" * 70)
    if written:
        avg = sum(latencies) / len(latencies) / 1000 if latencies else 0.0
        print(f"[summary] 이번 실행 {written}건 → {args.log_path}")
        print(f"  정상 {tally['ok']} / 검증실패(invalid) {tally['invalid']} / 파싱실패 {tally['parse_error']}"
              f" | 규칙위반 {violations_total}건 | 평균 {avg:.1f}s")
        print(f"  누적 레코드 {count_records(args.log_path)}건 (model={args.model})")
    if failed:
        print(f"[summary] 실패 {len(failed)}건(기록 안 됨):")
        for sid, why in failed:
            print(f"  - {sid}: {why}")

    # 6) git push
    exit_code = 0 if not failed else 1
    if args.git_push and written:
        pushed, message = git_push_log(args.log_path, written, args.repo_root)
        if pushed:
            print(f"[git] {message}")
        else:
            _push_help(args.log_path, args.repo_root, message)
            exit_code = 3

    # 기본 경로로 실행했고 --no-news 로그가 존재하면 뉴스 제외 버전도 연속 재주입
    if (
        not args.no_news
        and not explicit_paths
        and args.limit is None
        and not args.only_run_id
        and DEFAULT_NONEWS_SOURCE_LOG.exists()
    ):
        sub_argv = [
            "--no-news",
            "--base-url", args.base_url,
            "--api-key", args.api_key,
            "--model", args.model,
            "--temperature", str(args.temperature),
            "--seed", str(args.seed),
            "--max-tokens", str(args.max_tokens),
            "--timeout", str(args.timeout),
            "--retries", str(args.retries),
            "--repo-root", str(args.repo_root),
        ]
        if args.json_mode:
            sub_argv.append("--json-mode")
        if args.json_schema:
            sub_argv.append("--json-schema")
        if args.date:
            sub_argv.extend(["--date", args.date])
        if args.force:
            sub_argv.append("--force")
        if args.dry_run:
            sub_argv.append("--dry-run")
        if args.no_preflight:
            sub_argv.append("--no-preflight")
        if args.git_push:
            sub_argv.append("--git-push")
        print("\n[info] 뉴스 제외(--no-news) 스냅샷도 연속 실행합니다...")
        sub_code = main(sub_argv)
        if sub_code != 0 and exit_code == 0:
            exit_code = sub_code
    return exit_code


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\n[interrupted] 이미 기록된 스냅샷은 그대로 남습니다.", file=sys.stderr)
        sys.exit(130)
