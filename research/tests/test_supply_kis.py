"""장중 수급 가집계 수집 모듈(supply_kis.py) 오프라인 테스트 (표준 라이브러리 unittest).

실행:
    python -m unittest discover -s research/tests -v

KIS 실서버를 부르지 않는다 — 로컬 mock HTTP 서버로 토큰 발급·가집계 응답을 대체하고,
토큰 캐시 파일은 임시 디렉터리로 돌린다(실계좌 토큰이 저장소에 남지 않게).
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.parse
from datetime import datetime, timezone, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

RESEARCH_DIR = Path(__file__).resolve().parent.parent
if str(RESEARCH_DIR) not in sys.path:
    sys.path.insert(0, str(RESEARCH_DIR))

import supply_kis  # noqa: E402

KST = timezone(timedelta(hours=9))


class MockKIS:
    """토큰 발급 + investor-trend-estimate 응답을 흉내내는 로컬 서버."""

    def __init__(self, estimate_map=None, token_status=200, token_body=None, rt_cd="0"):
        self.estimate_map = estimate_map or {}
        self.requests: list[dict] = []
        outer = self
        outer.token_status = token_status
        outer.token_body = token_body
        outer.rt_cd = rt_cd

        class Handler(BaseHTTPRequestHandler):
            def _send(self, status: int, payload: dict):
                raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self):  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                outer.requests.append({"method": "POST", "path": self.path, "body": body})
                if self.path.startswith("/oauth2/tokenP"):
                    if outer.token_status == 200:
                        self._send(200, outer.token_body or {
                            "access_token": "mock-token",
                            "access_token_token_expired": "2099-01-01 00:00:00",
                            "expires_in": 86400,
                        })
                    else:
                        self._send(outer.token_status, {"error_code": "EGW00133",
                                                        "error_description": "발급 요청 과다"})
                    return
                self._send(404, {"error": "not found"})

            def do_GET(self):  # noqa: N802
                parsed = urllib.parse.urlparse(self.path)
                query = dict(urllib.parse.parse_qsl(parsed.query))
                outer.requests.append({
                    "method": "GET", "path": parsed.path, "query": query,
                    "tr_id": self.headers.get("tr_id"),
                    "authorization": self.headers.get("authorization"),
                    "appkey": self.headers.get("appkey"),
                })
                if parsed.path == supply_kis.PATH_ESTIMATE:
                    rows = outer.estimate_map.get(query.get("MKSC_SHRN_ISCD", ""), [])
                    self._send(200, {"rt_cd": outer.rt_cd, "msg1": "정상", "output2": rows})
                    return
                self._send(404, {"error": "not found"})

            def log_message(self, *args):  # 조용히
                return

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    @property
    def base_url(self):
        return f"http://127.0.0.1:{self.port}"

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


DEFAULT_ESTIMATE = {
    "005930": [
        {"bsop_hour_gb": "1", "frgn_fake_ntby_qty": "1000", "orgn_fake_ntby_qty": "0", "sum_fake_ntby_qty": "1000"},
        {"bsop_hour_gb": "5", "frgn_fake_ntby_qty": "12500", "orgn_fake_ntby_qty": "-3400", "sum_fake_ntby_qty": "9100"},
    ],
    "000660": [
        {"bsop_hour_gb": "3", "frgn_fake_ntby_qty": "-800", "orgn_fake_ntby_qty": "2200", "sum_fake_ntby_qty": "1400"},
    ],
}

MONDAY_INTRADAY = datetime(2026, 12, 14, 14, 50, tzinfo=KST)   # 입력 5구간(14:30)이 지난 시각
MONDAY_EARLY = datetime(2026, 12, 14, 9, 45, tzinfo=KST)       # 첫 입력(09:30)만 있어야 하는 시각
SATURDAY = datetime(2026, 12, 12, 10, 5, tzinfo=KST)


class SupplyTestBase(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self._orig_cache = supply_kis.TOKEN_CACHE_PATH
        supply_kis.TOKEN_CACHE_PATH = Path(self.tmpdir.name) / ".kis_token_cache.json"
        self._env_backup = {k: os.environ.get(k) for k in ("KIS_APP_KEY", "KIS_APP_SECRET", "KIS_ACCESS_TOKEN", "SUPABASE_URL", "SUPABASE_KEY")}
        os.environ["KIS_APP_KEY"] = "test-app-key"
        os.environ["KIS_APP_SECRET"] = "test-app-secret"
        for k in ("KIS_ACCESS_TOKEN", "SUPABASE_URL", "SUPABASE_KEY"):
            os.environ.pop(k, None)
        self.servers: list[MockKIS] = []

    def tearDown(self):
        for s in self.servers:
            s.close()
        supply_kis.TOKEN_CACHE_PATH = self._orig_cache
        for k, v in self._env_backup.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmpdir.cleanup()

    def start(self, **kwargs) -> MockKIS:
        s = MockKIS(**kwargs)
        self.servers.append(s)
        return s


class TestWindow(unittest.TestCase):
    def test_window(self):
        self.assertTrue(supply_kis.in_provisional_window(MONDAY_INTRADAY))
        self.assertTrue(supply_kis.in_provisional_window(datetime(2026, 12, 14, 9, 40, tzinfo=KST)))
        self.assertTrue(supply_kis.in_provisional_window(datetime(2026, 12, 14, 15, 30, tzinfo=KST)))
        # 개장 직후(첫 입력 전)와 장외는 호출하지 않는다 — 전일 가집계 오인 방지
        self.assertFalse(supply_kis.in_provisional_window(datetime(2026, 12, 14, 9, 0, tzinfo=KST)))
        self.assertFalse(supply_kis.in_provisional_window(datetime(2026, 12, 14, 8, 0, tzinfo=KST)))
        self.assertFalse(supply_kis.in_provisional_window(datetime(2026, 12, 14, 15, 45, tzinfo=KST)))
        self.assertFalse(supply_kis.in_provisional_window(SATURDAY))

    def test_expected_slot(self):
        self.assertEqual(supply_kis.expected_slot(datetime(2026, 12, 14, 9, 45, tzinfo=KST)), 1)
        self.assertEqual(supply_kis.expected_slot(datetime(2026, 12, 14, 10, 15, tzinfo=KST)), 2)
        self.assertEqual(supply_kis.expected_slot(datetime(2026, 12, 14, 13, 40, tzinfo=KST)), 4)
        self.assertEqual(supply_kis.expected_slot(datetime(2026, 12, 14, 14, 50, tzinfo=KST)), 5)


class TestFetch(SupplyTestBase):
    def test_collects_and_parses_latest_slot(self):
        server = self.start(estimate_map=DEFAULT_ESTIMATE)
        res = supply_kis.fetch_provisional_supply(
            [{"ticker": "005930"}, {"ticker": "000660"}, {"ticker": "035420"}],
            now=MONDAY_INTRADAY, base_url=server.base_url,
        )
        self.assertTrue(res["available"])
        self.assertEqual(res["coverage"], 2)
        self.assertEqual(res["total"], 3)
        self.assertEqual(res["stocks"]["005930"], {"foreign": 12500, "institution": -3400, "sum": 9100})
        self.assertEqual(res["stocks"]["000660"], {"foreign": -800, "institution": 2200, "sum": 1400})
        self.assertNotIn("035420", res["stocks"])      # 빈 응답 종목은 제외
        self.assertIn(res["slot"], ("14:30", "11:20"))
        self.assertEqual(res["token_source"], "issued")
        # TR/토큰 헤더가 실제로 실려 나갔는지
        gets = [r for r in server.requests if r["method"] == "GET"]
        self.assertTrue(gets)
        self.assertTrue(all(r["tr_id"] == "HHPTJ04160200" for r in gets))
        self.assertTrue(all(r["authorization"] == "Bearer mock-token" for r in gets))
        self.assertTrue(all(r["appkey"] == "test-app-key" for r in gets))

    def test_outside_window_makes_no_requests(self):
        server = self.start(estimate_map=DEFAULT_ESTIMATE)
        res = supply_kis.fetch_provisional_supply(
            [{"ticker": "005930"}], now=SATURDAY, base_url=server.base_url
        )
        self.assertFalse(res["available"])
        self.assertIn("outside_market_hours", res["reason"])
        self.assertEqual(server.requests, [])

    def test_force_bypasses_window(self):
        # force는 "장외에도 원본을 보고 싶다"는 확인용 — 시간대 제한만 해제하고
        # 신선도(입력구간) 검사는 그대로 적용된다(전일 데이터가 실험에 섞이지 않도록).
        server = self.start(estimate_map={"005930": [
            {"bsop_hour_gb": "1", "frgn_fake_ntby_qty": "1000", "orgn_fake_ntby_qty": "0", "sum_fake_ntby_qty": "1000"}
        ]})
        res = supply_kis.fetch_provisional_supply(
            [{"ticker": "005930"}], now=SATURDAY, base_url=server.base_url, force=True
        )
        self.assertTrue(res["available"])
        self.assertEqual(res["slot"], "09:30")

    def test_missing_credentials(self):
        os.environ.pop("KIS_APP_KEY", None)
        os.environ.pop("KIS_APP_SECRET", None)
        server = self.start(estimate_map=DEFAULT_ESTIMATE)
        res = supply_kis.fetch_provisional_supply(
            [{"ticker": "005930"}], now=MONDAY_INTRADAY, base_url=server.base_url
        )
        self.assertFalse(res["available"])
        self.assertIn("token_unavailable", res["reason"])
        self.assertEqual(res["token_source"], "no_credentials")

    def test_empty_output2_reports_reason(self):
        server = self.start(estimate_map={})
        res = supply_kis.fetch_provisional_supply(
            [{"ticker": "005930"}], now=MONDAY_INTRADAY, base_url=server.base_url
        )
        self.assertFalse(res["available"])
        self.assertIn("empty_output2", res["reason"])

    def test_previous_session_slots_are_rejected(self):
        """09:45에 14:30(5구간) 값이 오면 직전 거래일 데이터로 보고 버린다(2026-12-12 실측 근거)."""
        server = self.start(estimate_map=DEFAULT_ESTIMATE)
        res = supply_kis.fetch_provisional_supply(
            [{"ticker": "005930"}], now=MONDAY_EARLY, base_url=server.base_url
        )
        self.assertFalse(res["available"])
        self.assertIn("stale_previous_session", res["reason"])
        self.assertEqual(res["stocks"], {})

    def test_token_cache_is_reused(self):
        server = self.start(estimate_map=DEFAULT_ESTIMATE)
        first = supply_kis.fetch_provisional_supply(
            [{"ticker": "005930"}], now=MONDAY_INTRADAY, base_url=server.base_url
        )
        self.assertEqual(first["token_source"], "issued")
        second = supply_kis.fetch_provisional_supply(
            [{"ticker": "005930"}], now=MONDAY_INTRADAY, base_url=server.base_url
        )
        self.assertEqual(second["token_source"], "cache")   # 두 번째는 발급 요청을 하지 않는다
        posts = [r for r in server.requests if r["method"] == "POST"]
        self.assertEqual(len(posts), 1)

    def test_env_token_skips_issuance(self):
        os.environ["KIS_ACCESS_TOKEN"] = "pre-issued"
        server = self.start(estimate_map=DEFAULT_ESTIMATE)
        res = supply_kis.fetch_provisional_supply(
            [{"ticker": "005930"}], now=MONDAY_INTRADAY, base_url=server.base_url
        )
        self.assertEqual(res["token_source"], "env")
        self.assertEqual([r for r in server.requests if r["method"] == "POST"], [])


class MockSupabase:
    """stock_kis_token_cache 테이블을 흉내내는 로컬 서버 (GET 조회·POST upsert)."""

    def __init__(self, rows=None):
        self.rows = rows or []
        self.requests: list[dict] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _send(self, status: int, payload=None, body: bytes | None = None):
                raw = body if body is not None else json.dumps(payload or [], ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):  # noqa: N802
                parsed = urllib.parse.urlparse(self.path)
                outer.requests.append({"method": "GET", "path": parsed.path, "query": parsed.query,
                                       "apikey": self.headers.get("apikey")})
                if parsed.path == "/rest/v1/stock_kis_token_cache":
                    self._send(200, outer.rows)
                    return
                self._send(404, {"error": "not found"})

            def do_POST(self):  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                outer.requests.append({"method": "POST", "path": self.path, "body": body,
                                       "prefer": self.headers.get("Prefer")})
                outer.rows = body
                self._send(201, body)

            def log_message(self, *args):
                return

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    @property
    def base_url(self):
        return f"http://127.0.0.1:{self.port}"

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class TestSupabaseTokenCache(SupplyTestBase):
    """2026-12-21 — Supabase 토큰 캐시로 '아침 1회 발급 → 당일 재사용'이 되는지."""

    def _start_supabase(self, rows=None):
        s = MockSupabase(rows=rows)
        self.addCleanup(s.close)
        os.environ["SUPABASE_URL"] = s.base_url
        os.environ["SUPABASE_KEY"] = "test-supabase-key"
        return s

    def test_reads_token_from_supabase_without_issuing(self):
        supabase = self._start_supabase([{
            "access_token": "real:db-token",
            "expires_at": (datetime.now(timezone.utc) + timedelta(hours=20)).isoformat(),
        }])
        server = self.start(estimate_map=DEFAULT_ESTIMATE)
        res = supply_kis.fetch_provisional_supply(
            [{"ticker": "005930"}], now=MONDAY_INTRADAY, base_url=server.base_url
        )
        self.assertEqual(res["token_source"], "supabase")
        self.assertTrue(res["available"])
        self.assertEqual([r for r in server.requests if r["method"] == "POST"], [])
        gets = [r for r in server.requests if r["method"] == "GET"]
        self.assertTrue(all(r["authorization"] == "Bearer db-token" for r in gets))
        self.assertTrue(any(r["path"] == "/rest/v1/stock_kis_token_cache" for r in supabase.requests))
        self.assertTrue(all(r["apikey"] == "test-supabase-key" for r in supabase.requests))

    def test_expired_supabase_token_is_ignored_and_new_one_saved(self):
        supabase = self._start_supabase([{
            "access_token": "real:old-token",
            "expires_at": (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(),
        }])
        server = self.start(estimate_map=DEFAULT_ESTIMATE)
        res = supply_kis.fetch_provisional_supply(
            [{"ticker": "005930"}], now=MONDAY_INTRADAY, base_url=server.base_url
        )
        self.assertEqual(res["token_source"], "issued")
        posts = [r for r in supabase.requests if r["method"] == "POST"]
        self.assertEqual(len(posts), 1)
        body = posts[0]["body"]
        self.assertEqual(body[0]["id"], 1)
        self.assertEqual(body[0]["access_token"], "real:mock-token")
        self.assertIn("merge-duplicates", posts[0]["prefer"])
        self.assertGreater(body[0]["expires_at"], datetime.now(timezone.utc).isoformat())

    def test_missing_supabase_env_prints_reason(self):
        server = self.start(estimate_map=DEFAULT_ESTIMATE)
        import io
        from contextlib import redirect_stdout
        buf = io.StringIO()
        with redirect_stdout(buf):
            res = supply_kis.fetch_provisional_supply(
                [{"ticker": "005930"}], now=MONDAY_INTRADAY, base_url=server.base_url
            )
        self.assertEqual(res["token_source"], "issued")
        self.assertIn("SUPABASE_URL/SUPABASE_KEY 미설정", buf.getvalue())


class TestParseRows(unittest.TestCase):
    def test_parse_picks_max_slot(self):
        values, slot = supply_kis._parse_rows(DEFAULT_ESTIMATE["005930"])
        self.assertEqual(slot, 5)
        self.assertEqual(values["foreign"], 12500)

    def test_parse_handles_commas_and_blank(self):
        values, slot = supply_kis._parse_rows([
            {"bsop_hour_gb": "2", "frgn_fake_ntby_qty": "1,234", "orgn_fake_ntby_qty": "", "sum_fake_ntby_qty": None}
        ])
        self.assertEqual(slot, 2)
        self.assertEqual(values, {"foreign": 1234, "institution": 0, "sum": 0})

    def test_parse_empty(self):
        self.assertEqual(supply_kis._parse_rows([]), ({}, 0))


if __name__ == "__main__":
    unittest.main(verbosity=2)
