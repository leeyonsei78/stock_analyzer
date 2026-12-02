"""run_openai_experiment.py 오프라인 테스트 (표준 라이브러리 unittest만 사용).

실행:
    python -m unittest discover -s research/tests -v
    # 또는
    python research/tests/test_run_openai_experiment.py

네트워크를 쓰지 않는다: 시장 스냅샷은 tests/fixtures/*.json fixture로 대체하고,
OpenAI 호출은 로컬 mock HTTP 서버(OPENAI_BASE_URL 오버라이드)로 대체한다.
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
FIXTURE = TESTS_DIR / "fixtures" / "market_snapshot_sample.json"

_spec = importlib.util.spec_from_file_location("run_openai_experiment", RESEARCH_DIR / "run_openai_experiment.py")
roe = importlib.util.module_from_spec(_spec)
sys.modules["run_openai_experiment"] = roe
_spec.loader.exec_module(roe)  # type: ignore[union-attr]


# ------------------------------------------------------------------ mock OpenAI
class MockOpenAI:
    """미리 정한 (status, body) 순서대로 응답하는 로컬 서버."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.requests: list[dict] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                outer.requests.append({"path": self.path, "body": body,
                                       "authorization": self.headers.get("Authorization")})
                status, payload = outer.responses.pop(0) if len(outer.responses) > 1 else outer.responses[0]
                raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *args):  # 조용히
                return

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()


def completion(content: str, finish_reason: str = "stop") -> dict:
    return {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "created": 1764554400,
        "model": roe.MODEL_ID,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": content},
                     "finish_reason": finish_reason}],
        "usage": {"prompt_tokens": 4200, "completion_tokens": 380, "total_tokens": 4580},
    }


def valid_payload() -> str:
    picks = [
        {"rank": 1, "ticker": "005930", "name": "삼성전자", "action": "매수(분할)", "confidence": 0.61,
         "rationale": "외국인 순매수 3일 연속, 당일 +1.36%로 과열 아님.", "risk": "반도체 업황 둔화"},
        {"rank": 2, "ticker": "000660" if False else "000660", "name": "SK하이닉스", "action": "매수(분할)",
         "confidence": 0.58, "rationale": "HBM 수요 지속, 지수 대비 강세.", "risk": "단기 차익실현"},
        {"rank": 3, "ticker": "035420", "name": "NAVER", "action": "매수(분할)", "confidence": 0.52,
         "rationale": "플랫폼 광고 회복 기대.", "risk": "규제 리스크"},
        {"rank": 4, "ticker": "105560", "name": "KB금융", "action": "관망", "confidence": 0.45,
         "rationale": "금리 변동성 대기.", "risk": "금리 급등"},
        {"rank": 5, "ticker": "207940", "name": "삼성바이오로직스", "action": "관망", "confidence": 0.42,
         "rationale": "수주 공백.", "risk": "수주 지연"},
    ]
    return json.dumps({"market_view": "외국인 순매수에 코스피 5,300선 회복, 반도체 주도.",
                       "picks": picks}, ensure_ascii=False)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.log = self.dir / "log.jsonl"
        self.preview = self.dir / "preview.json"
        self._env = dict(os.environ)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)
        self.tmp.cleanup()

    def run_main(self, extra):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = roe.main(["--fixture", str(FIXTURE), "--log-path", str(self.log),
                             "--preview-path", str(self.preview), *extra])
        return code, out.getvalue(), err.getvalue()

    def read_log(self):
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines() if line.strip()]


class TestDryRun(Base):
    def test_dry_run_writes_preview_and_skips_log(self):
        os.environ.pop("OPENAI_API_KEY", None)
        code, out, err = self.run_main(["--dry-run"])
        self.assertEqual(code, 0, err)
        self.assertTrue(self.preview.exists())
        self.assertFalse(self.log.exists(), "dry-run은 연구 로그를 남기면 안 된다")
        preview = json.loads(self.preview.read_text(encoding="utf-8"))
        self.assertTrue(preview["dry_run"])
        self.assertEqual(preview["model"], "gpt-5.4-mini")
        self.assertEqual(preview["prompt_version"], "v2-alpha-filter")
        self.assertEqual(len(preview["hashes"]["prompt_sha256"]), 64)
        self.assertEqual(preview["request_preview"]["temperature"], 0.0)
        self.assertEqual(preview["request_preview"]["seed"], 42)
        self.assertEqual(preview["determinism"]["seed_requested"], 42)
        msg = preview["request_preview"]["messages"]
        self.assertEqual([m["role"] for m in msg], ["system", "user"])
        # 규칙 스냅샷이 시스템 프롬프트에 그대로 포함되어야 한다
        self.assertIn("v2-alpha-filter", msg[0]["content"])
        self.assertIn("추격 매수 필터", msg[0]["content"])
        # 50종목이 모두 유저 프롬프트에 들어가야 한다
        stocks = json.loads((RESEARCH_DIR / "universe_50.json").read_text(encoding="utf-8"))["stocks"]
        for stock in stocks:
            self.assertIn(stock["ticker"], msg[1]["content"])
        self.assertIn("dry-run", out)

    def test_dry_run_prints_prompt(self):
        code, out, _ = self.run_main(["--dry-run", "--print-prompt"])
        self.assertEqual(code, 0)
        self.assertIn("[SYSTEM PROMPT]", out)
        self.assertIn("[USER PROMPT]", out)

    def test_prompt_is_deterministic(self):
        fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
        universe = roe.load_universe()
        now = roe.kst_now().replace(microsecond=0)
        a = roe.build_prompts(universe, fixture["quotes"], fixture["indices"], fixture["news"], now)
        b = roe.build_prompts(universe, fixture["quotes"], fixture["indices"], fixture["news"], now)
        self.assertEqual(a, b)
        # 입력 dict 순서가 달라도 결과가 같아야 한다(정렬 고정)
        shuffled = dict(reversed(list(fixture["quotes"].items())))
        c = roe.build_prompts(universe, shuffled, fixture["indices"], fixture["news"], now)
        self.assertEqual(a, c)


class TestMissingKey(Base):
    def test_missing_key_exits_1_with_guidance(self):
        os.environ.pop("OPENAI_API_KEY", None)
        code, out, err = self.run_main([])
        self.assertEqual(code, 1)
        self.assertIn("OPENAI_API_KEY", err)
        self.assertFalse(self.log.exists())


class TestLivePath(Base):
    def test_success_appends_single_record(self):
        os.environ["OPENAI_API_KEY"] = "sk-test-not-real"
        with MockOpenAI([(200, completion(valid_payload()))]) as mock:
            os.environ["OPENAI_BASE_URL"] = f"http://127.0.0.1:{mock.port}/v1"
            code, out, err = self.run_main([])
            sent = mock.requests[0]
        self.assertEqual(code, 0, err + out)
        self.assertEqual(sent["path"], "/v1/chat/completions")
        self.assertEqual(sent["authorization"], "Bearer sk-test-not-real")
        self.assertEqual(sent["body"]["model"], "gpt-5.4-mini")
        self.assertEqual(sent["body"]["response_format"], {"type": "json_object"})
        self.assertEqual(sent["body"]["temperature"], 0.0)
        self.assertEqual(sent["body"]["seed"], 42)

        records = self.read_log()
        self.assertEqual(len(records), 1)
        rec = records[0]
        self.assertEqual(rec["status"], "ok")
        self.assertEqual(rec["experiment_arm"], "T1-LLM-Fixed-API")
        self.assertEqual(rec["model"], "gpt-5.4-mini")
        self.assertEqual(rec["prompt_version"], "v2-alpha-filter")
        self.assertEqual(rec["schema"], "openai_fixed_experiment/1")
        self.assertTrue(rec["timestamp_kst"].endswith("+09:00"))
        self.assertEqual(len(rec["picks_snapshot"]), 5)
        self.assertEqual(rec["picks_snapshot"][0]["ticker"], "005930")
        self.assertIsNotNone(rec["picks_snapshot"][0]["price_at_recommendation"])
        self.assertEqual(len(rec["quotes"]), 50)
        self.assertTrue(rec["validation"]["ok"])
        self.assertEqual(rec["raw_response"]["id"], "chatcmpl-test")
        self.assertEqual(rec["raw_response"]["usage"]["total_tokens"], 4580)
        self.assertEqual(rec["usage"]["completion_tokens"], 380)
        self.assertEqual(rec["parameters_effective"]["model"], "gpt-5.4-mini")

        # 결정론 파라미터가 로그에 명시되어야 한다
        self.assertEqual(rec["determinism"]["temperature_requested"], 0.0)
        self.assertEqual(rec["determinism"]["seed_requested"], 42)
        self.assertEqual(rec["determinism"]["temperature_sent"], 0.0)
        self.assertEqual(rec["determinism"]["seed_sent"], 42)
        self.assertTrue(rec["determinism"]["seed_supported"])

        # Deterministic Replay: 전송한 입력 원문 전체가 로그에 남아야 한다
        self.assertEqual(rec["system_prompt"], sent["body"]["messages"][0]["content"])
        self.assertEqual(rec["user_prompt"], sent["body"]["messages"][1]["content"])
        self.assertIn("추격 매수 필터", rec["system_prompt"])          # 동결 규칙 원문 포함
        self.assertIn("코스피", rec["user_prompt"])                    # 지수 블록
        self.assertIn("005930", rec["user_prompt"])                    # 50종목 시세 요약
        for stock in json.loads((RESEARCH_DIR / "universe_50.json").read_text(encoding="utf-8"))["stocks"]:
            self.assertIn(stock["ticker"] + " | " + stock["name"], rec["user_prompt"])
        self.assertEqual(rec["hashes"]["prompt_sha256"],
                         roe.sha256_text(rec["system_prompt"] + "\n\n" + rec["user_prompt"]))
        # 재주입 가능성: 같은 입력에서 프롬프트를 다시 조립하면 동일 해시
        fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
        again = roe.build_prompts(roe.load_universe(), fixture["quotes"], fixture["indices"],
                                  fixture["news"], roe.kst_now())
        self.assertEqual(again[0], rec["system_prompt"], "system 프롬프트는 시각과 무관하게 고정")
        self.assertEqual(rec["news"][0]["title"], fixture["news"][0]["title"], "뉴스 원문 보존")

    def test_invalid_pick_count_logs_error_and_exits_1(self):
        os.environ["OPENAI_API_KEY"] = "sk-test-not-real"
        four = json.loads(valid_payload())
        four["picks"] = four["picks"][:4]
        with MockOpenAI([(200, completion(json.dumps(four, ensure_ascii=False)))]) as mock:
            os.environ["OPENAI_BASE_URL"] = f"http://127.0.0.1:{mock.port}/v1"
            code, out, err = self.run_main([])
        self.assertEqual(code, 1)
        rec = self.read_log()[0]
        self.assertEqual(rec["status"], "error")
        self.assertEqual(rec["stage"], "validate")
        self.assertTrue(any("개수" in e for e in rec["validation"]["errors"]))

    def test_out_of_universe_ticker_rejected(self):
        os.environ["OPENAI_API_KEY"] = "sk-test-not-real"
        bad = json.loads(valid_payload())
        bad["picks"][0]["ticker"] = "999999"
        with MockOpenAI([(200, completion(json.dumps(bad, ensure_ascii=False)))]) as mock:
            os.environ["OPENAI_BASE_URL"] = f"http://127.0.0.1:{mock.port}/v1"
            code, _, _ = self.run_main([])
        self.assertEqual(code, 1)
        rec = self.read_log()[0]
        self.assertTrue(any("999999" in e for e in rec["validation"]["errors"]))

    def test_overheat_buy_is_flagged_but_recorded(self):
        os.environ["OPENAI_API_KEY"] = "sk-test-not-real"
        with MockOpenAI([(200, completion(valid_payload()))]) as mock:
            os.environ["OPENAI_BASE_URL"] = f"http://127.0.0.1:{mock.port}/v1"
            code, _, _ = self.run_main([])
        self.assertEqual(code, 0)
        rec = self.read_log()[0]
        flagged = [v for v in rec["validation"]["rule_violations"] if "추격매수" in v]
        self.assertTrue(flagged, "fixture의 +4% 종목 매수는 규칙 위반으로 남아야 한다")
        self.assertTrue(rec["validation"]["ok"], "규칙 위반은 관측 기록이며 실행 실패는 아니다")

    def test_temperature_unsupported_is_retried_without_it(self):
        os.environ["OPENAI_API_KEY"] = "sk-test-not-real"
        err400 = (400, {"error": {"message": "Unsupported parameter: 'temperature' is not supported with this model.",
                                  "type": "invalid_request_error", "param": "temperature", "code": "unsupported_parameter"}})
        with MockOpenAI([err400, (200, completion(valid_payload()))]) as mock:
            os.environ["OPENAI_BASE_URL"] = f"http://127.0.0.1:{mock.port}/v1"
            code, out, err = self.run_main([])
            second = mock.requests[1]["body"]
        self.assertEqual(code, 0, err)
        self.assertNotIn("temperature", second)
        self.assertEqual(second.get("seed"), 42, "temperature만 빼고 seed는 유지")
        rec = self.read_log()[0]
        self.assertEqual(rec["status"], "ok")
        self.assertTrue(any(a.get("removed") == "temperature" for a in rec["parameter_adjustments"]))
        self.assertEqual([a["status"] for a in rec["http_attempts"]], [400, 200])
        self.assertIsNone(rec["determinism"]["temperature_sent"])
        self.assertEqual(rec["determinism"]["seed_sent"], 42)

    def test_seed_unsupported_is_retried_without_it(self):
        os.environ["OPENAI_API_KEY"] = "sk-test-not-real"
        err400 = (400, {"error": {"message": "Unrecognized request argument supplied: seed",
                                  "type": "invalid_request_error", "code": "unknown_parameter"}})
        with MockOpenAI([err400, (200, completion(valid_payload()))]) as mock:
            os.environ["OPENAI_BASE_URL"] = f"http://127.0.0.1:{mock.port}/v1"
            code, _, err = self.run_main([])
            second = mock.requests[1]["body"]
        self.assertEqual(code, 0, err)
        self.assertNotIn("seed", second)
        self.assertEqual(second["temperature"], 0.0)
        rec = self.read_log()[0]
        self.assertFalse(rec["determinism"]["seed_supported"])
        self.assertIsNone(rec["determinism"]["seed_sent"])
        self.assertTrue(any(a.get("removed") == "seed" for a in rec["parameter_adjustments"]))

    def test_api_error_logged_and_exits_1(self):
        os.environ["OPENAI_API_KEY"] = "sk-test-not-real"
        err401 = (401, {"error": {"message": "Incorrect API key provided.", "type": "invalid_request_error"}})
        with MockOpenAI([err401]) as mock:
            os.environ["OPENAI_BASE_URL"] = f"http://127.0.0.1:{mock.port}/v1"
            code, _, _ = self.run_main([])
        self.assertEqual(code, 1)
        rec = self.read_log()[0]
        self.assertEqual(rec["status"], "error")
        self.assertEqual(rec["stage"], "api")
        self.assertIn("401", rec["error"])

    def test_server_error_retried(self):
        os.environ["OPENAI_API_KEY"] = "sk-test-not-real"
        err500 = (500, {"error": {"message": "server error"}})
        with MockOpenAI([err500, (200, completion(valid_payload()))]) as mock:
            os.environ["OPENAI_BASE_URL"] = f"http://127.0.0.1:{mock.port}/v1"
            code, _, err = self.run_main([])
        self.assertEqual(code, 0, err)
        self.assertEqual(len(self.read_log()), 1)


class TestReplay(Base):
    def _run(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            return roe.main(argv), out.getvalue(), err.getvalue()

    def test_replay_reinjects_logged_prompt_and_matches(self):
        os.environ["OPENAI_API_KEY"] = "sk-test-not-real"
        with MockOpenAI([(200, completion(valid_payload()))]) as mock:
            os.environ["OPENAI_BASE_URL"] = f"http://127.0.0.1:{mock.port}/v1"
            code, _, err = self.run_main([])
        self.assertEqual(code, 0, err)

        with MockOpenAI([(200, completion(valid_payload()))]) as mock:
            os.environ["OPENAI_BASE_URL"] = f"http://127.0.0.1:{mock.port}/v1"
            code, out, err = self._run(["--replay", "--log-path", str(self.log)])
            resent = mock.requests[0]["body"]
        self.assertEqual(code, 0, err)

        first, second = self.read_log()
        # 수집 없이 로그의 프롬프트를 그대로 재주입했는가
        self.assertEqual(resent["messages"][0]["content"], first["system_prompt"])
        self.assertEqual(resent["messages"][1]["content"], first["user_prompt"])
        self.assertEqual(second["replay"]["of_run_id"], first["run_id"])
        self.assertTrue(second["replay"]["identical_picks_in_order"])
        self.assertTrue(second["replay"]["same_prompt_sha256"])
        self.assertEqual(resent["temperature"], 0.0)
        self.assertEqual(resent["seed"], 42)
        self.assertIn("replay", out)

    def test_replay_detects_divergence(self):
        os.environ["OPENAI_API_KEY"] = "sk-test-not-real"
        with MockOpenAI([(200, completion(valid_payload()))]) as mock:
            os.environ["OPENAI_BASE_URL"] = f"http://127.0.0.1:{mock.port}/v1"
            self.run_main([])

        drift = json.loads(valid_payload())
        drift["picks"][0]["ticker"] = "051910"
        drift["picks"][0]["name"] = "LG화학"
        with MockOpenAI([(200, completion(json.dumps(drift, ensure_ascii=False)))]) as mock:
            os.environ["OPENAI_BASE_URL"] = f"http://127.0.0.1:{mock.port}/v1"
            code, _, err = self._run(["--replay", "--log-path", str(self.log)])
        self.assertEqual(code, 0, err)
        second = self.read_log()[1]
        self.assertFalse(second["replay"]["identical_picks_in_order"])
        self.assertNotEqual(second["replay"]["previous_picks"], second["replay"]["replay_picks"])


class TestNoNewsOption(Base):
    def test_dry_run_with_no_news_omits_news_section(self):
        code, out, err = self.run_main(["--dry-run", "--no-news"])
        self.assertEqual(code, 0, err)
        self.assertTrue(self.preview.exists())
        preview = json.loads(self.preview.read_text(encoding="utf-8"))
        self.assertEqual(preview["experiment_arm"], roe.ARM_NONEWS)
        self.assertTrue(preview["run_id"].endswith("-nonews"))
        self.assertEqual(preview["news"], [])
        self.assertTrue(preview["input_summary"]["no_news"])
        self.assertNotIn("당일 증시 뉴스 헤드라인", preview["user_prompt"])
        self.assertIn("순수 수치 데이터 조건", preview["user_prompt"])

    def test_live_with_no_news_logs_arm_nonews(self):
        os.environ["OPENAI_API_KEY"] = "sk-test-not-real"
        with MockOpenAI([(200, completion(valid_payload()))]) as mock:
            os.environ["OPENAI_BASE_URL"] = f"http://127.0.0.1:{mock.port}/v1"
            code, out, err = self.run_main(["--no-news"])
        self.assertEqual(code, 0, err)
        sent = mock.requests[0]
        self.assertNotIn("당일 증시 뉴스 헤드라인", sent["body"]["messages"][1]["content"])
        self.assertIn("순수 수치 데이터 조건", sent["body"]["messages"][1]["content"])
        rec = self.read_log()[0]
        self.assertEqual(rec["experiment_arm"], roe.ARM_NONEWS)
        self.assertTrue(rec["run_id"].endswith("-nonews"))
        self.assertEqual(rec["news"], [])
        self.assertTrue(rec["input_summary"]["no_news"])


class TestLogShape(unittest.TestCase):
    def test_log_is_jsonl_appendable(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "nested" / "log.jsonl"
            roe.append_log({"a": 1, "한글": "값"}, log)
            roe.append_log({"b": 2}, log)
            lines = log.read_text(encoding="utf-8").strip().splitlines()
            self.assertEqual(len(lines), 2)
            self.assertEqual(json.loads(lines[0])["한글"], "값")


if __name__ == "__main__":
    unittest.main(verbosity=2)
