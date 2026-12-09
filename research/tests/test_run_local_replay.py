"""run_local_replay.py 오프라인 테스트 (표준 라이브러리 unittest만 사용).

실행:
    python -m unittest discover -s research/tests -v

네트워크를 쓰지 않는다: 로컬 LLM 엔드포인트는 127.0.0.1 의 mock OpenAI 호환 서버로 대체하고,
소스 스냅샷은 (a) 합성 JSONL (b) 실제 `data/openai_gpt54mini_log.jsonl` 두 가지로 검증한다.
"""
from __future__ import annotations

import importlib.util
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
RESEARCH_DIR = TESTS_DIR.parent
REAL_SOURCE_LOG = RESEARCH_DIR / "data" / "openai_gpt54mini_log.jsonl"

_spec = importlib.util.spec_from_file_location("run_local_replay", RESEARCH_DIR / "run_local_replay.py")
rlr = importlib.util.module_from_spec(_spec)
sys.modules["run_local_replay"] = rlr
_spec.loader.exec_module(rlr)  # type: ignore[union-attr]

# 규칙 위반(+4%) 케이스를 만들기 위한 픽서 종목
QUOTES = {
    "005930": {"price": 194700.0, "change_pct": 1.56, "market_status": "OPEN"},
    "000660": {"price": 1295000.0, "change_pct": 4.69, "market_status": "OPEN"},   # 과열(+4% 이상)
    "035420": {"price": 164100.0, "change_pct": 0.43, "market_status": "OPEN"},
    "105560": {"price": 145600.0, "change_pct": 0.41, "market_status": "OPEN"},
    "207940": {"price": 1203000.0, "change_pct": -0.25, "market_status": "OPEN"},
    "010120": {"price": 144000.0, "change_pct": 9.42, "market_status": "OPEN"},    # 과열
}


def picks_content(tickers=("005930", "035420", "105560", "207940", "010120"),
                  actions=None) -> str:
    actions = actions or ["매수(분할)"] * len(tickers)
    picks = [
        {"rank": i, "ticker": t, "name": {"005930": "삼성전자", "000660": "SK하이닉스", "035420": "NAVER",
                                          "105560": "KB금융", "207940": "삼성바이오로직스",
                                          "010120": "LS ELECTRIC"}.get(t, t),
         "action": a, "confidence": 0.5, "rationale": "스냅샷 근거", "risk": "변동성"}
        for i, (t, a) in enumerate(zip(tickers, actions), 1)
    ]
    return json.dumps({"market_view": "테스트 시장관", "picks": picks}, ensure_ascii=False)


def completion(content: str, finish_reason: str = "stop", model: str = "qwen2.5:14b",
               usage: dict | None = None) -> dict:
    return {
        "id": "chatcmpl-local-test",
        "object": "chat.completion",
        "created": 1764554400,
        "model": model,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": content},
                     "finish_reason": finish_reason}],
        "usage": usage if usage is not None else {"prompt_tokens": 4977, "completion_tokens": 700, "total_tokens": 5677},
    }


class MockLocal:
    """OpenAI 호환 최소 서버. GET /models, POST /chat/completions, POST /api/show."""

    def __init__(self, responses, models=("qwen2.5:14b",), context_length: int | None = None):
        self.responses = list(responses)
        self.models = list(models)
        self.context_length = context_length
        self.requests: list[dict] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _send(self, status: int, payload):
                raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):  # noqa: N802
                outer.requests.append({"method": "GET", "path": self.path})
                if self.path.rstrip("/").endswith("/v1/models"):
                    self._send(200, {"object": "list", "data": [{"id": m, "object": "model"} for m in outer.models]})
                else:
                    self._send(404, {"error": {"message": "not found"}})

            def do_POST(self):  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
                outer.requests.append({"method": "POST", "path": self.path, "body": body,
                                       "authorization": self.headers.get("Authorization")})
                if self.path.rstrip("/").endswith("/api/show"):
                    if outer.context_length is None:
                        self._send(404, {"error": "not an ollama server"})
                    else:
                        self._send(200, {"model_info": {"qwen2.context_length": outer.context_length},
                                         "parameters": f"num_ctx {outer.context_length}"})
                    return
                if not outer.responses:
                    self._send(500, {"error": {"message": "no more mock responses"}})
                    return
                status, payload = outer.responses.pop(0) if len(outer.responses) > 1 else outer.responses[0]
                self._send(status, payload)

            def log_message(self, *args):
                return

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"

    @property
    def chat_requests(self) -> list[dict]:
        return [r for r in self.requests if r["method"] == "POST" and r["path"].endswith("/chat/completions")]

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()


def source_record(run_id: str = "20261201T090000+0900-gpt-5.4-mini",
                  timestamp: str = "2026-12-01T09:00:00+09:00",
                  quotes: dict | None = None,
                  system: str = "SYSTEM RULES: 추격 매수 필터 +4% ...",
                  user: str = "USER SNAPSHOT: 50종목 시세 ...") -> dict:
    return {
        "schema": "openai_fixed_experiment/1",
        "run_id": run_id,
        "experiment_arm": "T1-LLM-Fixed-API",
        "model": "gpt-5.4-mini",
        "timestamp_kst": timestamp,
        "status": "ok",
        "system_prompt": system,
        "user_prompt": user,
        "quotes": dict(quotes if quotes is not None else QUOTES),
        "hashes": {"prompt_sha256": rlr.t1.sha256_text(system + "\n\n" + user)},
    }


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.source = self.dir / "source.jsonl"
        self.log = self.dir / "local.jsonl"
        self._env = dict(os.environ)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)
        self.tmp.cleanup()

    def write_source(self, records: list[dict]):
        self.source.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n",
                               encoding="utf-8")

    def run_main(self, extra, source: Path | None = None):
        argv = ["--source-log", str(source or self.source), "--log-path", str(self.log), *extra]
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = rlr.main(argv)
        return code, out.getvalue(), err.getvalue()

    def read_log(self) -> list[dict]:
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines() if line.strip()]


# ------------------------------------------------------------------ JSON 추출 단위 테스트
class TestJsonExtraction(unittest.TestCase):
    def test_direct_json(self):
        obj, err, how = rlr.extract_json_object('{"picks": [1]}')
        self.assertEqual(obj, {"picks": [1]})
        self.assertIsNone(err)
        self.assertEqual(how, "direct")

    def test_code_fence_with_prose(self):
        text = "아래는 결과입니다.\n```json\n" + picks_content() + "\n```\n참고하세요."
        obj, err, how = rlr.extract_json_object(text)
        self.assertIsNone(err)
        self.assertEqual(how, "code_fence")
        self.assertEqual(len(obj["picks"]), 5)

    def test_embedded_json_with_braces_inside_strings(self):
        text = ('설명: {"market_view": "지수 {상승} 흐름", "picks": [{"rank": 1, "ticker": "005930", '
                '"action": "매수(분할)", "rationale": "수치 {인용}", "confidence": 0.5}]} 끝')
        obj, err, how = rlr.extract_json_object(text)
        self.assertIsNone(err)
        self.assertEqual(how, "embedded")
        self.assertEqual(obj["picks"][0]["ticker"], "005930")
        self.assertEqual(obj["market_view"], "지수 {상승} 흐름")

    def test_truncated_response_repaired(self):
        full = picks_content()
        truncated = full[: int(len(full) * 0.8)]  # max_tokens로 잘린 상황
        obj, err, how = rlr.extract_json_object(truncated)
        self.assertIsNotNone(obj, f"복구 실패: {err}")
        self.assertEqual(how, "repaired_truncated")
        self.assertIn("picks", obj)
        self.assertGreaterEqual(len(obj["picks"]), 3)

    def test_no_json_returns_error(self):
        obj, err, how = rlr.extract_json_object("죄송합니다. 답변을 생성할 수 없습니다.")
        self.assertIsNone(obj)
        self.assertIsNone(how)
        self.assertIn("찾지 못했습니다", err)

    def test_empty_content(self):
        obj, err, _ = rlr.extract_json_object("")
        self.assertIsNone(obj)
        self.assertIn("비어", err)

    def test_korean_schema_normalization(self):
        korean_text = '''```json
{
  "종목": [
    {"종목명": "LG에너지솔루션", "비고": "2차전지 산업 성장"},
    {"종목명": "카카오페이", "비고": "플랫폼 성장"},
    {"종목명": "SK스퀘어", "비고": "과열 주의 필요"},
    {"종목명": "삼성전자", "비고": "외인 매수"},
    {"종목명": "삼성SDI", "비고": "기술 개발"}
  ]
}
```'''
        obj, err, how = rlr.extract_json_object(korean_text)
        self.assertIsNone(err)
        self.assertEqual(how, "code_fence")

        universe = {
            "stocks": [
                {"ticker": "373220", "name": "LG에너지솔루션"},
                {"ticker": "377300", "name": "카카오페이"},
                {"ticker": "402340", "name": "SK스퀘어"},
                {"ticker": "005930", "name": "삼성전자"},
                {"ticker": "006400", "name": "삼성SDI"},
            ]
        }
        quotes = {"402340": {"change_pct": 5.84}}
        norm = rlr.normalize_parsed_picks(obj, universe, quotes)
        self.assertIn("picks", norm)
        self.assertEqual(len(norm["picks"]), 5)
        self.assertEqual(norm["picks"][0]["ticker"], "373220")
        self.assertEqual(norm["picks"][0]["action"], "매수(분할)")
        self.assertEqual(norm["picks"][2]["ticker"], "402340")
        self.assertEqual(norm["picks"][2]["action"], "관망")  # 과열/주의 키워드로 관망 자동 추론


# ------------------------------------------------ 종목코드 정규화(ticker↔name, 영문 별칭)
class TestTickerNameNormalization(unittest.TestCase):
    """로컬 LLM이 `ticker` 자리에 종목명·영문명을 넣거나 ticker↔name 을 뒤바꿔 출력한 경우
    `normalize_parsed_picks` 가 유니버스 50종목 코드로 되돌리는지 검증한다.
    (실제 `local_llm_log.jsonl` 의 `status: invalid` 사례를 그대로 재현)
    """

    @classmethod
    def setUpClass(cls):
        cls.universe = rlr.t1.load_universe()
        cls.names = {s["ticker"]: s["name"] for s in cls.universe["stocks"]}

    def normalize_one(self, pick: dict, quotes: dict | None = None) -> dict:
        obj = {"picks": [dict(pick)]}
        out = rlr.normalize_parsed_picks(obj, self.universe, quotes or {})
        return out["picks"][0]

    def assert_normalized(self, pick: dict, ticker: str) -> None:
        got = self.normalize_one(pick)
        self.assertEqual(got["ticker"], ticker, f"{pick} → {got}")
        self.assertEqual(got["name"], self.names[ticker], f"{pick} → {got}")

    # (a) ticker 자리에 한글 종목명
    def test_korean_name_in_ticker_field(self):
        for name, ticker in (
            ("삼성전자", "005930"),
            ("SK하이닉스", "000660"),
            ("카카오페이", "377300"),
            ("SK스퀘어", "402340"),
            ("LG전자", "066570"),
            ("하이브", "352820"),
            ("SK텔레콤", "017670"),
            ("현대차", "005380"),
            ("삼성바이오로직스", "207940"),
        ):
            self.assert_normalized({"ticker": name, "name": name, "action": "매수(분할)"}, ticker)

    # (b) 이름 안에 섞인 6자리 코드
    def test_code_inside_name(self):
        for raw, ticker in (
            ("SK텔레콤(017670)", "017670"),
            ("삼성전자(005930)", "005930"),
            ("LG에너지솔루션 (373220)", "373220"),
            ("[005930] 삼성전자", "005930"),
        ):
            self.assert_normalized({"ticker": raw, "name": raw, "action": "관망"}, ticker)

    # (c) 영문 종목명·별칭
    def test_english_alias_in_ticker_or_name(self):
        for raw, ticker in (
            ("Samsung Electronics", "005930"),
            ("Samsung Electronics Co., Ltd.", "005930"),
            ("SK Hynix", "000660"),
            ("Kakao Pay", "377300"),
            ("SK Square", "402340"),
            ("HYBE", "352820"),
            ("Hyundai Motor", "005380"),
            ("LG Electronics", "066570"),
            ("LG Energy Solution", "373220"),
            ("Samsung Biologics", "207940"),
            ("Samsung SDI", "006400"),
            ("POSCO Holdings", "005490"),
            ("Kia", "000270"),
            ("Celltrion", "068270"),
            ("Hanwha Ocean", "042660"),
            ("EcoPro BM", "247540"),
            ("Krafton", "259960"),
            ("AmorePacific", "090430"),
            ("Rainbow Robotics", "277810"),
            ("Hanmi Semiconductor", "042700"),
            ("KB Financial Group", "105560"),
            ("Shinhan Financial Group", "055550"),
            ("Shinhan", "055550"),
        ):
            # ticker 자리에 영문명
            self.assert_normalized({"ticker": raw, "name": "", "action": "매수(분할)"}, ticker)
            # name 자리에만 영문명 (ticker 는 종목명)
            self.assert_normalized({"ticker": self.names[ticker], "name": raw, "action": "매수(분할)"}, ticker)

    # (steering) ticker↔name 이 서로 뒤바뀐 케이스
    def test_swapped_ticker_and_name(self):
        for ticker, name in (
            ("카카오페이", "377300"),
            ("POSCO홀딩스", "005490"),
            ("LS ELECTRIC", "010120"),
            ("크래프톤", "259960"),
            ("삼성전자", "005930"),
        ):
            self.assert_normalized({"ticker": ticker, "name": name, "action": "매수(분할)"}, name)

    # (d) 유니버스 밖 가짜 종목·코드는 그대로 두고 검증에서 걸러지게 유지
    def test_unknown_values_stay_invalid(self):
        cases = (
            {"ticker": "096983", "name": "당"},
            {"ticker": "당000", "name": "당000"},
            {"ticker": "326000", "name": "당차전지"},
            {"ticker": "", "name": "당에너지솔루션"},
            {"ticker": "", "name": "당페이"},
            {"ticker": "123456", "name": "없는종목"},
        )
        for pick in cases:
            got = self.normalize_one({**pick, "action": "매수(분할)"})
            self.assertEqual(got["ticker"], pick["ticker"], f"{pick} 가 임의로 바뀌면 안 된다: {got}")
            ok, errors, _ = rlr.t1.validate_response(
                {"picks": [got, got, got, got, got]}, {}, self.universe
            )
            self.assertFalse(ok, f"{pick} 는 invalid 여야 한다: {errors}")

    # 실제 로그 재현: 5픽 전체가 정규화 후 정상 통과
    def test_five_picks_normalize_to_ok(self):
        raw = json.dumps({
            "market_view": "테스트 시장관",
            "picks": [
                {"rank": 1, "ticker": "카카오페이", "name": "Kakao Pay", "action": "매수(분할)"},
                {"rank": 2, "ticker": "SK스퀘어", "name": "402340", "action": "관망"},
                {"rank": 3, "ticker": "삼성전자", "name": "삼성전자(005930)", "action": "매수(분할)"},
                {"rank": 4, "ticker": "SK하이닉스", "name": "SK하이닉스", "action": "관망"},
                {"rank": 5, "ticker": "LG에너지솔루션", "name": "LG에너지솔루션", "action": "매수(분할)"},
            ],
        }, ensure_ascii=False)
        parsed, err, _ = rlr.extract_json_object("```json\n" + raw + "\n```")
        self.assertIsNone(err)
        normalized = rlr.normalize_parsed_picks(parsed, self.universe, {})
        self.assertEqual(
            [p["ticker"] for p in normalized["picks"]],
            ["377300", "402340", "005930", "000660", "373220"],
        )
        ok, errors, _ = rlr.t1.validate_response(normalized, {}, self.universe)
        self.assertTrue(ok, errors)

    # 숫자만 있는 정상 코드·이미 정규화된 픽은 그대로 둔다
    def test_already_normalized_untouched(self):
        got = self.normalize_one({"ticker": "035420", "name": "NAVER", "action": "관망"})
        self.assertEqual(got["ticker"], "035420")
        self.assertEqual(got["name"], "NAVER")


# ------------------------------------------------------------------ 스킵/필터
class TestSkipLogic(Base):
    def test_skips_already_recorded_pair(self):
        rec_a = source_record("20261201T090000+0900-gpt-5.4-mini", "2026-12-01T09:00:00+09:00")
        rec_b = source_record("20261201T100000+0900-gpt-5.4-mini", "2026-12-01T10:00:00+09:00")
        self.write_source([rec_a, rec_b])
        self.log.write_text(json.dumps({"source_run_id": rec_a["run_id"], "model": "qwen2.5:14b",
                                        "status": "ok"}, ensure_ascii=False) + "\n", encoding="utf-8")

        with MockLocal([(200, completion(picks_content()))]) as mock:
            code, out, err = self.run_main(["--base-url", mock.base_url])
            chats = mock.chat_requests
        self.assertEqual(code, 0, err + out)
        self.assertEqual(len(chats), 1, "이미 기록된 스냅샷은 호출하면 안 된다")
        self.assertEqual(len(self.read_log()), 2)
        self.assertEqual(self.read_log()[-1]["source_run_id"], rec_b["run_id"])
        self.assertIn("이미 기록됨 1건", out)

    def test_same_snapshot_other_model_is_not_skipped(self):
        rec = source_record()
        self.write_source([rec])
        self.log.write_text(json.dumps({"source_run_id": rec["run_id"], "model": "qwen2.5:14b",
                                        "status": "ok"}, ensure_ascii=False) + "\n", encoding="utf-8")
        with MockLocal([(200, completion(picks_content(), model="exaone3.5:7.8b"))],
                       models=("exaone3.5:7.8b",)) as mock:
            code, _, err = self.run_main(["--base-url", mock.base_url, "--model", "exaone3.5:7.8b"])
            chats = mock.chat_requests
        self.assertEqual(code, 0, err)
        self.assertEqual(len(chats), 1)
        self.assertEqual(self.read_log()[-1]["model"], "exaone3.5:7.8b")

    def test_force_reruns_recorded_snapshot(self):
        rec = source_record()
        self.write_source([rec])
        self.log.write_text(json.dumps({"source_run_id": rec["run_id"], "model": "qwen2.5:14b",
                                        "status": "parse_error"}, ensure_ascii=False) + "\n", encoding="utf-8")
        with MockLocal([(200, completion(picks_content()))]) as mock:
            code, _, err = self.run_main(["--base-url", mock.base_url, "--force"])
            chats = mock.chat_requests
        self.assertEqual(code, 0, err)
        self.assertEqual(len(chats), 1)
        self.assertEqual(len(self.read_log()), 2)

    def test_date_filter_and_limit(self):
        self.write_source([
            source_record("A1", "2026-12-01T09:00:00+09:00"),
            source_record("A2", "2026-12-01T10:00:00+09:00"),
            source_record("A3", "2026-12-02T09:00:00+09:00"),
        ])
        with MockLocal([(200, completion(picks_content()))]) as mock:
            code, out, err = self.run_main(["--base-url", mock.base_url, "--date", "2026-12-01", "--limit", "1"])
            chats = mock.chat_requests
        self.assertEqual(code, 0, err + out)
        self.assertEqual(len(chats), 1)
        self.assertEqual(self.read_log()[0]["source_run_id"], "A1")

    def test_only_run_id(self):
        self.write_source([source_record("A1", "2026-12-01T09:00:00+09:00"),
                           source_record("A2", "2026-12-01T10:00:00+09:00")])
        with MockLocal([(200, completion(picks_content()))]) as mock:
            code, _, err = self.run_main(["--base-url", mock.base_url, "--only-run-id", "A2"])
            chats = mock.chat_requests
        self.assertEqual(code, 0, err)
        self.assertEqual(len(chats), 1)
        self.assertEqual(self.read_log()[0]["source_run_id"], "A2")

    def test_no_pending_returns_zero_without_call(self):
        rec = source_record()
        self.write_source([rec])
        self.log.write_text(json.dumps({"source_run_id": rec["run_id"], "model": "qwen2.5:14b"}) + "\n",
                            encoding="utf-8")
        with MockLocal([(200, completion(picks_content()))]) as mock:
            code, out, _ = self.run_main(["--base-url", mock.base_url, "--no-preflight"])
            chats = mock.chat_requests
        self.assertEqual(code, 0)
        self.assertEqual(chats, [])
        self.assertIn("새로 실행할 스냅샷이 없습니다", out)


# ------------------------------------------------------------------ 호출·기록 내용
class TestReplayRecord(Base):
    def test_prompt_is_byte_identical_and_recorded(self):
        rec = source_record()
        self.write_source([rec])
        with MockLocal([(200, completion(picks_content()))]) as mock:
            code, _, err = self.run_main(["--base-url", mock.base_url])
            sent = mock.chat_requests[0]
        self.assertEqual(code, 0, err)

        # ── 공정 비교의 핵심: Arm 1이 실제 전송한 프롬프트가 바이트 단위로 같아야 한다
        self.assertEqual(sent["body"]["messages"][0]["content"], rec["system_prompt"])
        self.assertEqual(sent["body"]["messages"][1]["content"], rec["user_prompt"])
        self.assertEqual(sent["body"]["model"], "qwen2.5:14b")
        self.assertEqual(sent["body"]["temperature"], 0.0)
        self.assertEqual(sent["body"]["seed"], 42)
        self.assertEqual(sent["body"]["max_tokens"], 2000)
        self.assertFalse(sent["body"].get("stream", False))

        record = self.read_log()[0]
        self.assertEqual(record["schema"], "local_llm_replay/1")
        self.assertEqual(record["experiment_arm"], "T1-Local-OpenWeight")
        self.assertEqual(record["track"], "B-Fixed50")
        self.assertEqual(record["source_run_id"], rec["run_id"])
        self.assertEqual(record["source_model"], "gpt-5.4-mini")
        self.assertEqual(record["model"], "qwen2.5:14b")
        self.assertEqual(record["model_reported"], "qwen2.5:14b")
        self.assertEqual(record["prompt_sha256"], rec["hashes"]["prompt_sha256"])
        self.assertEqual(record["prompt_sha256_recomputed"], rec["hashes"]["prompt_sha256"])
        self.assertEqual(record["prompt_sha256"], record["prompt_sha256_recomputed"])
        self.assertTrue(record["timestamp_kst"].endswith("+09:00"))
        self.assertGreater(record["latency_ms"], 0)
        self.assertEqual(record["usage"]["total_tokens"], 5677)
        self.assertGreater(record["tokens_per_sec"], 0)
        self.assertEqual(record["status"], "ok")
        self.assertTrue(record["validation"]["ok"])
        self.assertEqual(len(record["picks_snapshot"]), 5)
        self.assertEqual(record["picks_snapshot"][0]["ticker"], "005930")
        self.assertEqual(record["picks_snapshot"][0]["price_at_recommendation"], 194700.0)
        self.assertEqual(record["picks_snapshot"][0]["recommended_at_kst"], rec["timestamp_kst"])
        self.assertEqual(record["raw_response"]["id"], "chatcmpl-local-test")
        self.assertFalse(record["parameters_modified_from_track_default"])

    def test_code_fenced_local_output_is_parsed(self):
        self.write_source([source_record()])
        fenced = "물론입니다. 아래 JSON이 답입니다.\n```json\n" + picks_content() + "\n```"
        with MockLocal([(200, completion(fenced))]) as mock:
            code, _, err = self.run_main(["--base-url", mock.base_url])
        self.assertEqual(code, 0, err)
        rec = self.read_log()[0]
        self.assertEqual(rec["status"], "ok")
        self.assertEqual(rec["parse_strategy"], "code_fence")
        self.assertIsNone(rec["parse_error"])
        self.assertEqual(rec["response_content"], fenced)

    def test_rule_violation_is_recorded_but_not_a_failure(self):
        self.write_source([source_record()])
        # 000660 은 +4.69% (과열) → 매수 선택 시 규칙 위반, 010120 은 +9.42% (과열)
        content = picks_content(tickers=("000660", "005930", "035420", "105560", "207940"),
                                actions=("매수(분할)", "매수(분할)", "매수(분할)", "관망", "관망"))
        with MockLocal([(200, completion(content))]) as mock:
            code, _, err = self.run_main(["--base-url", mock.base_url])
        self.assertEqual(code, 0, err)
        rec = self.read_log()[0]
        self.assertEqual(rec["status"], "ok")
        self.assertTrue(rec["validation"]["ok"])
        self.assertEqual(len(rec["rule_violations"]), 1)
        self.assertIn("000660", rec["rule_violations"][0])
        self.assertIn("추격매수", rec["rule_violations"][0])
        self.assertEqual(rec["validation"]["rule_violations"], rec["rule_violations"])

    def test_parse_error_is_recorded_and_counts_as_done(self):
        self.write_source([source_record()])
        with MockLocal([(200, completion("죄송하지만 JSON으로 답할 수 없습니다."))]) as mock:
            code, _, _ = self.run_main(["--base-url", mock.base_url])
        self.assertEqual(code, 0, "파싱 실패는 실행 실패가 아니라 기록 대상이다")
        rec = self.read_log()[0]
        self.assertEqual(rec["status"], "parse_error")
        self.assertIn("찾지 못했습니다", rec["parse_error"])
        self.assertIsNone(rec["parsed"])
        self.assertEqual(rec["validation"]["ok"], False)

        # 두 번째 실행에서는 같은 (source_run_id, model)을 건너뛴다
        with MockLocal([(200, completion(picks_content()))]) as mock:
            code, out, _ = self.run_main(["--base-url", mock.base_url])
            self.assertEqual(mock.chat_requests, [])
        self.assertEqual(code, 0)
        self.assertIn("새로 실행할 스냅샷이 없습니다", out)

    def test_invalid_pick_count_marks_invalid(self):
        self.write_source([source_record()])
        bad = json.loads(picks_content())
        bad["picks"] = bad["picks"][:4]
        with MockLocal([(200, completion(json.dumps(bad, ensure_ascii=False)))]) as mock:
            code, _, _ = self.run_main(["--base-url", mock.base_url])
        self.assertEqual(code, 0)
        rec = self.read_log()[0]
        self.assertEqual(rec["status"], "invalid")
        self.assertTrue(any("개수" in e for e in rec["validation"]["errors"]))

    def test_temperature_rejected_is_stripped_and_recorded(self):
        self.write_source([source_record()])
        err400 = (400, {"error": {"message": "Unsupported parameter: 'temperature' is not supported with this model.",
                                  "type": "invalid_request_error", "code": "unsupported_parameter"}})
        with MockLocal([err400, (200, completion(picks_content()))]) as mock:
            code, _, err = self.run_main(["--base-url", mock.base_url])
            second = mock.chat_requests[1]["body"]
        self.assertEqual(code, 0, err)
        self.assertNotIn("temperature", second)
        self.assertEqual(second["seed"], 42)
        rec = self.read_log()[0]
        self.assertEqual(rec["status"], "ok")
        self.assertTrue(any(a.get("removed") == "temperature" for a in rec["parameter_adjustments"]))
        self.assertNotIn("temperature", rec["parameters_effective"])

    def test_server_error_retried(self):
        self.write_source([source_record()])
        with MockLocal([(500, {"error": {"message": "boom"}}), (200, completion(picks_content()))]) as mock:
            code, _, err = self.run_main(["--base-url", mock.base_url, "--retries", "1"])
        self.assertEqual(code, 0, err)
        self.assertEqual([a["status"] for a in self.read_log()[0]["http_attempts"]], [500, 200])

    def test_json_mode_sends_response_format(self):
        self.write_source([source_record()])
        with MockLocal([(200, completion(picks_content()))]) as mock:
            self.run_main(["--base-url", mock.base_url, "--json-mode"])
            sent = mock.chat_requests[0]["body"]
        self.assertEqual(sent["response_format"], {"type": "json_object"})
        self.assertEqual(self.read_log()[0]["parameters_requested"]["response_format"], {"type": "json_object"})

    def test_json_schema_sends_exact_schema_and_records_mode(self):
        """--json-schema 는 프롬프트를 건드리지 않고 출력 뼈대만 서버에서 강제한다."""
        rec = source_record()
        self.write_source([rec])
        with MockLocal([(200, completion(picks_content()))]) as mock:
            code, out, err = self.run_main(["--base-url", mock.base_url, "--json-schema"])
            sent = mock.chat_requests[0]["body"]
        self.assertEqual(code, 0, err + out)

        # 프롬프트는 바이트 단위로 그대로
        self.assertEqual(sent["messages"][0]["content"], rec["system_prompt"])
        self.assertEqual(sent["messages"][1]["content"], rec["user_prompt"])

        fmt = sent["response_format"]
        self.assertEqual(fmt["type"], "json_schema")
        self.assertEqual(fmt["json_schema"]["name"], "stock_picks")
        self.assertIs(fmt["json_schema"]["strict"], True)
        schema = fmt["json_schema"]["schema"]
        self.assertEqual(schema["required"], ["market_view", "picks"])
        picks = schema["properties"]["picks"]
        self.assertEqual((picks["minItems"], picks["maxItems"]), (5, 5))
        item = picks["items"]
        self.assertEqual(sorted(item["required"]),
                         sorted(["rank", "ticker", "name", "action", "confidence", "rationale", "risk"]))
        self.assertEqual(item["properties"]["action"]["enum"], ["매수(분할)", "관망"])
        self.assertEqual(item["properties"]["rank"]["type"], "integer")
        self.assertEqual(item["properties"]["confidence"]["type"], "number")

        logged = self.read_log()[0]
        self.assertEqual(logged["status"], "ok")
        self.assertEqual(logged["parameters_requested"]["response_format"], fmt)
        self.assertEqual(logged["response_format_mode"], "json_schema")
        self.assertFalse(logged["response_format_fallback"])
        self.assertEqual(logged["parameters_effective"]["response_format"]["type"], "json_schema")
        self.assertEqual(logged["parameter_adjustments"], [])

    def test_json_schema_rejected_falls_back_to_json_object(self):
        self.write_source([source_record()])
        err400 = (400, {"error": {"message": "Unsupported parameter: 'response_format' is not supported with this model.",
                                  "type": "invalid_request_error", "code": "unsupported_parameter"}})
        with MockLocal([err400, (200, completion(picks_content()))]) as mock:
            code, _, err = self.run_main(["--base-url", mock.base_url, "--json-schema"])
            first, second = mock.chat_requests[0]["body"], mock.chat_requests[1]["body"]
        self.assertEqual(code, 0, err)
        self.assertEqual(first["response_format"]["type"], "json_schema")
        self.assertEqual(second["response_format"], {"type": "json_object"}, "스키마 거부 시 json_object 로 낮춰 재시도")

        logged = self.read_log()[0]
        self.assertEqual(logged["status"], "ok")
        self.assertEqual(logged["parameters_requested"]["response_format"]["type"], "json_schema")
        self.assertEqual(logged["parameters_effective"]["response_format"], {"type": "json_object"})
        self.assertEqual(logged["response_format_mode"], "json_schema->json_object")
        self.assertTrue(logged["response_format_fallback"])
        self.assertTrue(any(a.get("removed") == "response_format:json_schema"
                            for a in logged["parameter_adjustments"]))
        self.assertEqual([a["status"] for a in logged["http_attempts"]], [400, 200])

    def test_json_schema_survives_other_param_stripping(self):
        self.write_source([source_record()])
        err400 = (400, {"error": {"message": "Unsupported parameter: 'temperature' is not supported with this model."}})
        with MockLocal([err400, (200, completion(picks_content()))]) as mock:
            code, _, err = self.run_main(["--base-url", mock.base_url, "--json-schema"])
            second = mock.chat_requests[1]["body"]
        self.assertEqual(code, 0, err)
        self.assertNotIn("temperature", second)
        self.assertEqual(second["response_format"]["type"], "json_schema", "다른 파라미터 거부로 스키마를 잃으면 안 된다")
        self.assertEqual(self.read_log()[0]["response_format_mode"], "json_schema")

    def test_auto_chained_nonews_run_receives_json_schema(self):
        """뉴스 포함 실행이 뉴스 제외를 자동 연속 실행할 때도 --json-schema 가 전달돼야 한다."""
        news_path = self.dir / "news.jsonl"
        nonews_path = self.dir / "nonews.jsonl"
        news_path.write_text(json.dumps(source_record("N1", "2026-12-03T10:00:00+09:00"), ensure_ascii=False) + "\n",
                             encoding="utf-8")
        nonews_path.write_text(json.dumps(source_record("X1", "2026-12-03T10:00:00+09:00"), ensure_ascii=False) + "\n",
                               encoding="utf-8")
        saved = (rlr.DEFAULT_SOURCE_LOG, rlr.DEFAULT_LOCAL_LOG,
                 rlr.DEFAULT_NONEWS_SOURCE_LOG, rlr.DEFAULT_NONEWS_LOCAL_LOG)
        try:
            rlr.DEFAULT_SOURCE_LOG = news_path
            rlr.DEFAULT_LOCAL_LOG = self.dir / "local.jsonl"
            rlr.DEFAULT_NONEWS_SOURCE_LOG = nonews_path
            rlr.DEFAULT_NONEWS_LOCAL_LOG = self.dir / "local_nonews.jsonl"
            with MockLocal([(200, completion(picks_content()))]) as mock:
                out, err = io.StringIO(), io.StringIO()
                with redirect_stdout(out), redirect_stderr(err):
                    code = rlr.main(["--base-url", mock.base_url, "--json-schema"])
                chats = mock.chat_requests
            nonews_log = [json.loads(x) for x in (self.dir / "local_nonews.jsonl").read_text(encoding="utf-8").splitlines()
                          if x.strip()]
        finally:
            (rlr.DEFAULT_SOURCE_LOG, rlr.DEFAULT_LOCAL_LOG,
             rlr.DEFAULT_NONEWS_SOURCE_LOG, rlr.DEFAULT_NONEWS_LOCAL_LOG) = saved
        self.assertEqual(code, 0, err.getvalue() + out.getvalue())
        self.assertEqual(len(chats), 2, "뉴스 포함 1건 + 자동 연속 뉴스 제외 1건")
        for chat in chats:
            self.assertEqual(chat["body"]["response_format"]["type"], "json_schema")
        self.assertEqual(len(nonews_log), 1)
        self.assertEqual(nonews_log[0]["response_format_mode"], "json_schema")

    def test_json_schema_and_json_mode_are_mutually_exclusive(self):
        self.write_source([source_record()])
        with self.assertRaises(SystemExit) as ctx:
            with redirect_stderr(io.StringIO()):
                self.run_main(["--json-schema", "--json-mode"])
        self.assertEqual(ctx.exception.code, 2)

    def test_custom_parameters_are_flagged(self):
        self.write_source([source_record()])
        with MockLocal([(200, completion(picks_content()))]) as mock:
            self.run_main(["--base-url", mock.base_url, "--temperature", "0.3"])
        self.assertTrue(self.read_log()[0]["parameters_modified_from_track_default"])


# ------------------------------------------------------------------ 사전 점검·실패 처리
class TestPreflight(Base):
    def test_missing_model_exits_2(self):
        self.write_source([source_record()])
        with MockLocal([(200, completion(picks_content()))], models=("llama3.2:3b",)) as mock:
            code, _, err = self.run_main(["--base-url", mock.base_url, "--model", "qwen2.5:14b"])
            self.assertEqual(mock.chat_requests, [])
        self.assertEqual(code, 2)
        self.assertIn("llama3.2:3b", err)
        self.assertIn("ollama pull", err)

    def test_model_tag_variant_is_accepted(self):
        self.write_source([source_record()])
        with MockLocal([(200, completion(picks_content()))],
                       models=("qwen2.5:14b-instruct-q4_K_M",)) as mock:
            code, _, err = self.run_main(["--base-url", mock.base_url, "--model", "qwen2.5:14b"])
        self.assertEqual(code, 0, err)

    def test_small_context_aborts(self):
        # 실제 Arm 1 프롬프트와 비슷한 길이(≈6,000토큰 추정)로 만든다
        self.write_source([source_record(user="USER SNAPSHOT " + "가" * 9000)])
        with MockLocal([(200, completion(picks_content()))], context_length=4096) as mock:
            code, _, err = self.run_main(["--base-url", mock.base_url])
            self.assertEqual(mock.chat_requests, [])
        self.assertEqual(code, 2)
        self.assertIn("OLLAMA_CONTEXT_LENGTH", err)

    def test_large_context_passes_and_is_recorded(self):
        self.write_source([source_record()])
        with MockLocal([(200, completion(picks_content()))], context_length=8192) as mock:
            code, _, err = self.run_main(["--base-url", mock.base_url])
        self.assertEqual(code, 0, err)
        self.assertEqual(self.read_log()[0]["context_window"], 8192)

    def test_connection_refused_exits_1_and_writes_nothing(self):
        self.write_source([source_record()])
        # 아무도 듣지 않는 포트
        code, _, err = self.run_main(["--base-url", "http://127.0.0.1:9/v1", "--retries", "0"])
        self.assertEqual(code, 1)
        self.assertIn("연결", err)
        self.assertEqual(self.read_log(), [], "연결 실패는 기록하지 않고 다음 실행에서 재시도되어야 한다")

    def test_list_models(self):
        with MockLocal([], models=("qwen2.5:14b", "exaone3.5:7.8b")) as mock:
            code, out, _ = self.run_main(["--base-url", mock.base_url, "--list-models"])
        self.assertEqual(code, 0)
        self.assertIn("qwen2.5:14b", out)
        self.assertIn("exaone3.5:7.8b", out)

    def test_dry_run_does_not_call(self):
        self.write_source([source_record()])
        with MockLocal([(200, completion(picks_content()))]) as mock:
            code, out, _ = self.run_main(["--base-url", mock.base_url, "--dry-run"])
            self.assertEqual(mock.requests, [])
        self.assertEqual(code, 0)
        self.assertIn("dry-run", out)
        self.assertEqual(self.read_log(), [])


# ------------------------------------------------------------------ E2E: 실제 Arm 1 로그
class TestRealSourceLog(Base):
    def test_replays_first_real_snapshot_verbatim(self):
        self.assertTrue(REAL_SOURCE_LOG.exists(), "실제 Arm 1 로그가 필요하다")
        real = [json.loads(line) for line in REAL_SOURCE_LOG.read_text(encoding="utf-8").splitlines() if line.strip()]
        usable = [r for r in real if r.get("status") == "ok" and r.get("system_prompt")]
        self.assertGreaterEqual(len(usable), 1)
        expected = usable[0]

        with MockLocal([(200, completion(picks_content()))]) as mock:
            code, out, err = self.run_main(["--base-url", mock.base_url, "--limit", "1"],
                                          source=REAL_SOURCE_LOG)
            sent = mock.chat_requests[0]
        self.assertEqual(code, 0, err + out)

        self.assertEqual(sent["body"]["messages"][0]["content"], expected["system_prompt"])
        self.assertEqual(sent["body"]["messages"][1]["content"], expected["user_prompt"])
        self.assertIn("추격 매수 필터", sent["body"]["messages"][0]["content"])
        for ticker in ("005930", "000660", "035420"):
            self.assertIn(ticker, sent["body"]["messages"][1]["content"])

        rec = self.read_log()[0]
        self.assertEqual(rec["source_run_id"], expected["run_id"])
        self.assertEqual(rec["prompt_sha256"], expected["hashes"]["prompt_sha256"])
        self.assertEqual(rec["prompt_sha256"], rec["prompt_sha256_recomputed"])
        self.assertEqual(rec["source_timestamp_kst"], expected["timestamp_kst"])
        self.assertEqual(len(rec["picks_snapshot"]), 5)
        self.assertEqual(len(expected["quotes"]), 50)


# ------------------------------------------------------------------ git
class TestGitPush(Base):
    def test_git_push_failure_keeps_log_and_exits_3(self):
        self.write_source([source_record()])
        with MockLocal([(200, completion(picks_content()))]) as mock:
            code, _, err = self.run_main(["--base-url", mock.base_url, "--git-push",
                                          "--repo-root", str(self.dir / "not-a-repo")])
        self.assertEqual(code, 3)
        self.assertEqual(len(self.read_log()), 1, "푸시 실패해도 기록은 남아야 한다")
        self.assertIn("git add", err)
        self.assertIn("git push origin main", err)

    def test_git_pull_failure_is_not_fatal(self):
        self.write_source([source_record()])
        with MockLocal([(200, completion(picks_content()))]) as mock:
            code, _, err = self.run_main(["--base-url", mock.base_url, "--git-pull",
                                          "--repo-root", str(self.dir / "not-a-repo")])
        self.assertEqual(code, 0, err)
        self.assertEqual(len(self.read_log()), 1)
        self.assertIn("최신화 실패", err)

    def _git(self, cwd: Path, *args: str) -> str:
        import subprocess
        proc = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        return proc.stdout.strip()

    def test_git_push_commits_and_pushes_log(self):
        import subprocess
        if subprocess.run(["git", "--version"], capture_output=True).returncode != 0:
            self.skipTest("git 없음")
        work = self.dir / "work"
        bare = self.dir / "origin.git"
        (work / "research" / "data").mkdir(parents=True)
        self._git(self.dir, "init", "--bare", str(bare))
        self._git(self.dir, "init", "-b", "main", str(work))
        self._git(work, "config", "user.email", "test@example.com")
        self._git(work, "config", "user.name", "test")
        self._git(work, "remote", "add", "origin", str(bare))
        (work / "README.md").write_text("init\n", encoding="utf-8")
        self._git(work, "add", ".")
        self._git(work, "commit", "-m", "init")
        self._git(work, "push", "-u", "origin", "main")

        self.write_source([source_record()])
        log = work / "research" / "data" / "local_llm_log.jsonl"
        with MockLocal([(200, completion(picks_content()))]) as mock:
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                code = rlr.main(["--source-log", str(self.source), "--log-path", str(log),
                                 "--base-url", mock.base_url, "--git-push", "--repo-root", str(work)])
        self.assertEqual(code, 0, err.getvalue() + out.getvalue())
        self.assertIn("data(local-llm)", self._git(work, "log", "-1", "--pretty=%s"))
        shown = self._git(bare, "show", "main:research/data/local_llm_log.jsonl")
        self.assertIn("source_run_id", shown)


if __name__ == "__main__":
    unittest.main(verbosity=2)
