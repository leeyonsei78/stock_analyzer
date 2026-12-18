"""V3 파이프라인 단위 테스트 (slot_id · EW-50 · 스냅샷 V3 · 검증기 overall_ok · 공통 평가).

실행:
    python -m pytest research/tests/test_v3_pipeline.py -q
    python -m unittest research.tests.test_v3_pipeline -v
"""
from __future__ import annotations

import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
RESEARCH_DIR = TESTS_DIR.parent
FIXTURE = TESTS_DIR / "fixtures" / "market_snapshot_sample.json"

if str(RESEARCH_DIR) not in sys.path:
    sys.path.insert(0, str(RESEARCH_DIR))
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

import slot_utils  # noqa: E402
import ew_benchmark  # noqa: E402
import snapshot_writer  # noqa: E402
import eval_common  # noqa: E402
import verify_reproducibility as verify  # noqa: E402


def _load(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, RESEARCH_DIR / filename)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


roe = sys.modules.get("run_openai_experiment") or _load("run_openai_experiment", "run_openai_experiment.py")
rlr = sys.modules.get("run_local_replay") or _load("run_local_replay", "run_local_replay.py")

KST = timezone(timedelta(hours=9))


def _dt(y, m, d, hh, mm=0, ss=0):
    return datetime(y, m, d, hh, mm, ss, tzinfo=KST)


# ---------------------------------------------------------------- slot_utils
class TestSlotUtils(unittest.TestCase):
    def test_slot_id_floors_to_hour(self):
        self.assertEqual(slot_utils.slot_id(_dt(2027, 1, 4, 9, 3, 27)), "2027-01-04T09:00+09:00")
        self.assertEqual(slot_utils.slot_id(_dt(2027, 1, 4, 15, 59)), "2027-01-04T15:00+09:00")

    def test_canonical_within_10_minutes(self):
        self.assertEqual(slot_utils.slot_info(_dt(2027, 1, 4, 9, 0))["slot_status"], "canonical")
        self.assertEqual(slot_utils.slot_info(_dt(2027, 1, 4, 9, 10))["slot_status"], "canonical")
        info = slot_utils.slot_info(_dt(2027, 1, 4, 9, 11))
        self.assertEqual(info["slot_status"], "ad_hoc")
        self.assertTrue(info["ad_hoc"])
        self.assertEqual(info["slot_minute_offset"], 11)

    def test_slot_types(self):
        self.assertEqual(slot_utils.slot_info(_dt(2027, 1, 4, 9, 2), "KR_REGULAR")["slot_type"], "regular")
        self.assertEqual(slot_utils.slot_info(_dt(2027, 1, 4, 15, 2), "KR_REGULAR")["slot_type"], "regular")
        self.assertEqual(slot_utils.slot_info(_dt(2027, 1, 4, 16, 1), "KR_CLOSE")["slot_type"], "close")
        self.assertEqual(slot_utils.slot_info(_dt(2027, 1, 4, 8, 1), "KR_PREMARKET")["slot_type"], "premarket")
        self.assertEqual(slot_utils.slot_info(_dt(2027, 1, 4, 6, 0), "US_CLOSE")["slot_type"], "close")

    def test_slot_id_regex(self):
        self.assertTrue(slot_utils.is_valid_slot_id("2027-01-04T09:00+09:00"))
        self.assertFalse(slot_utils.is_valid_slot_id("2027-01-04T09:03+09:00"))
        self.assertFalse(slot_utils.is_valid_slot_id(None))
        self.assertFalse(slot_utils.is_valid_slot_id("2027-01-04T09:00"))

    def test_slot_fields_and_next_hour(self):
        f = slot_utils.slot_fields(_dt(2027, 1, 4, 13, 4), "KR_REGULAR")
        self.assertEqual(f["slot_id"], "2027-01-04T13:00+09:00")
        self.assertEqual(f["slot_status"], "canonical")
        self.assertEqual(slot_utils.next_hour_slot_id("2027-01-04T15:00+09:00"), "2027-01-04T16:00+09:00")


# ---------------------------------------------------------------- ew_benchmark
class TestEWBenchmark(unittest.TestCase):
    def _universe(self):
        return {"stocks": [{"ticker": "A"}, {"ticker": "B"}, {"ticker": "C"}]}

    def test_ew50_equal_weight_mean(self):
        quotes = {"A": {"change_pct": 1.0}, "B": {"change_pct": -0.5}, "C": {"change_pct": 0.25}}
        ew = ew_benchmark.compute_ew50(quotes, self._universe())
        self.assertAlmostEqual(ew["ew50_return"], 0.25, places=4)
        self.assertEqual(ew["ew50_n"], 3)
        self.assertEqual(ew["ew50_missing"], [])
        self.assertAlmostEqual(ew["ew50_level"], 1002.5, places=3)

    def test_ew50_records_missing_without_filling(self):
        quotes = {"A": {"change_pct": 1.0}, "B": {"change_pct": -0.5}}
        ew = ew_benchmark.compute_ew50(quotes, self._universe())
        self.assertEqual(ew["ew50_n"], 2)
        self.assertEqual(ew["ew50_missing"], ["C"])
        self.assertAlmostEqual(ew["ew50_return"], 0.25, places=4)

    def test_ew50_interval_return_from_levels(self):
        a = 1000.0
        b = 1010.0
        self.assertAlmostEqual(ew_benchmark.ew50_return_between(a, b), 1.0, places=4)
        self.assertIsNone(ew_benchmark.ew50_return_between(None, b))

    def test_index_summary_both_formats(self):
        idx1 = {"KOSPI": {"level": 5150.48, "change_pct": -0.06}, "KOSDAQ": {"level": 746.92, "change_pct": 0.47}}
        idx2 = {"KOSPI": {"price": 5150.48, "day_pct": -0.06, "prev_close": 5153.57}, "KOSDAQ": {"price": 746.92, "day_pct": 0.47}}
        for idx in (idx1, idx2):
            s = ew_benchmark.index_summary(idx)
            self.assertAlmostEqual(s["kospi_level"], 5150.48)
            self.assertAlmostEqual(s["kospi_change_pct"], -0.06)
            self.assertAlmostEqual(s["kosdaq_change_pct"], 0.47)

    def test_benchmark_block_fields(self):
        q = {"A": {"change_pct": 1.0}, "B": {"change_pct": -0.5}, "C": {"change_pct": 0.25}}
        idx = {"KOSPI": {"level": 5150.48, "change_pct": -0.06}}
        bm = ew_benchmark.benchmark_block(q, idx, self._universe())
        self.assertEqual(bm["ew50_return"], 0.25)
        self.assertEqual(bm["kospi_change_pct"], -0.06)
        fields = ew_benchmark.benchmark_fields(bm)
        self.assertEqual(fields["ew50_return"], 0.25)
        self.assertEqual(fields["ew50_level"], bm["ew50_level"])

    def test_regime_snapshot_records_breadth_supply_confidence(self):
        quotes = {
            "A": {"change_pct": 1.0, "volume": 100},
            "B": {"change_pct": -0.5, "volume": 200},
        }
        supply = {"A": {"foreign": 10, "institution": 5}, "B": {"foreign": -3, "institution": 2}}
        picks = [{"confidence": 0.61}, {"confidence": 0.42}]
        r = ew_benchmark.regime_snapshot(quotes, None, supply, picks)
        self.assertEqual(r["n_quotes"], 2)
        self.assertAlmostEqual(r["breadth_up_pct"], 50.0)
        self.assertEqual(r["volume_sum"], 300)
        self.assertEqual(r["supply_coverage"], 2)
        self.assertEqual(r["foreign_net_sum"], 7)
        self.assertEqual(r["institution_net_sum"], 7)
        self.assertEqual(r["supply_both_buy_count"], 1)
        self.assertAlmostEqual(r["mean_confidence"], 0.515, places=3)
        self.assertEqual(r["n_confidence_ge_0_6"], 1)


# ---------------------------------------------------------------- snapshot V3
def _quotes(start=100):
    return {
        "005930": {"name": "삼성전자", "price": start, "chg_pct": 1.0, "volume": 1000},
        "000660": {"name": "SK하이닉스", "price": start + 50, "chg_pct": -0.5, "volume": 2000},
    }


def _indices():
    return {"KOSPI": {"level": 5150.48, "change_pct": -0.06}, "KOSDAQ": {"level": 746.92, "change_pct": 0.47}}


class TestSnapshotV3(unittest.TestCase):
    def test_build_regular_snapshot_is_valid(self):
        snap = snapshot_writer.build_snapshot(
            market="KR_REGULAR", indices=_indices(), quotes=_quotes(),
            captured_at=_dt(2027, 1, 4, 9, 2, 10), news=[],
        )
        self.assertEqual(snap["schema_version"], "v3")
        self.assertEqual(snap["slot_id"], "2027-01-04T09:00+09:00")
        self.assertEqual(snap["slot_status"], "canonical")
        self.assertEqual(snap["session"], "regular")
        self.assertEqual(snap["price_basis"], "regular")
        self.assertIn("ew50_return", snap["benchmark"])
        self.assertAlmostEqual(snap["benchmark"]["ew50_return"], 0.25, places=3)
        ok, errors, kind = snapshot_writer.validate_snapshot(snap)
        self.assertTrue(ok, errors)
        self.assertEqual(kind, "v3")

    def test_build_kr_close_separates_official_close_and_nxt(self):
        snap = snapshot_writer.build_snapshot(
            market="KR_CLOSE", indices=_indices(), quotes=_quotes(start=100),
            official_close={"005930": 191100, "000660": 1222000},
            nxt={"005930": 191400, "000660": 1221500},
            captured_at=_dt(2027, 1, 4, 16, 1),
        )
        self.assertEqual(snap["price_basis"], "official_close")
        self.assertEqual(snap["session"], "close")
        q = snap["quotes"]["005930"]
        self.assertEqual(q["price"], 191100)          # 채점 기준가 = 공식 종가
        self.assertEqual(q["official_close"], 191100)
        self.assertEqual(q["nxt_price"], 191400)      # NXT 는 별도 필드로만
        self.assertEqual(snap["official_close"]["005930"], 191100)
        self.assertEqual(snap["nxt"]["005930"], 191400)
        ok, errors, _ = snapshot_writer.validate_snapshot(snap)
        self.assertTrue(ok, errors)

    def test_build_kr_close_requires_official_close(self):
        with self.assertRaises(ValueError):
            snapshot_writer.build_snapshot(
                market="KR_CLOSE", indices=_indices(), quotes=_quotes(),
                official_close={"005930": 191100}, nxt={"005930": 191400, "000660": 1221500},
                captured_at=_dt(2027, 1, 4, 16, 1),
            )

    def test_validate_v3_rejects_missing_keys(self):
        snap = snapshot_writer.build_snapshot(
            market="KR_REGULAR", indices=_indices(), quotes=_quotes(),
            captured_at=_dt(2027, 1, 4, 9, 2),
        )
        broken = dict(snap)
        broken.pop("benchmark")
        ok, errors, kind = snapshot_writer.validate_snapshot(broken)
        self.assertFalse(ok)
        self.assertEqual(kind, "v3")
        self.assertTrue(any("benchmark" in e for e in errors))

    def test_validate_v3_rejects_nxt_as_price_basis_on_close(self):
        snap = snapshot_writer.build_snapshot(
            market="KR_CLOSE", indices=_indices(), quotes=_quotes(start=100),
            official_close={"005930": 191100, "000660": 1222000},
            nxt={"005930": 191400, "000660": 1221500},
            captured_at=_dt(2027, 1, 4, 16, 1),
        )
        snap["price_basis"] = "nxt"       # 허용값 아님
        ok, errors, _ = snapshot_writer.validate_snapshot(snap)
        self.assertFalse(ok)

    def test_validate_v3_rejects_missing_nxt_fields_on_close(self):
        snap = snapshot_writer.build_snapshot(
            market="KR_CLOSE", indices=_indices(), quotes=_quotes(start=100),
            official_close={"005930": 191100, "000660": 1222000},
            nxt={"005930": 191400, "000660": 1221500},
            captured_at=_dt(2027, 1, 4, 16, 1),
        )
        del snap["quotes"]["005930"]["nxt_price"]
        ok, errors, _ = snapshot_writer.validate_snapshot(snap)
        self.assertFalse(ok)
        self.assertTrue(any("nxt_price" in e for e in errors))

    def test_legacy_v1_classified_not_error(self):
        legacy = {"timestamp_kst": "2026-12-09T16:00:00+09:00", "market": "KR_CLOSE", "indices": {}, "quotes": {"005930": {"price": 1}}}
        ok, errors, kind = snapshot_writer.validate_snapshot(legacy)
        self.assertTrue(ok)
        self.assertEqual(errors, [])
        self.assertEqual(kind, "legacy_v1")


# ---------------------------------------------------------------- verify_reproducibility
class TestVerifyOverallOk(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self._orig = (verify.ROOT, verify.SNAPSHOT_DIR, verify.MANIFEST_PATH, verify.TARGET_FILES,
                      getattr(verify, "_UNIVERSE_CACHE", None))
        verify.ROOT = self.root
        verify.SNAPSHOT_DIR = self.root / "research" / "data" / "snapshots"
        verify.SNAPSHOT_DIR.mkdir(parents=True)
        verify.MANIFEST_PATH = self.root / "research" / "data" / "data_manifest.json"
        (self.root / "research" / "data").mkdir(parents=True, exist_ok=True)
        verify._UNIVERSE_CACHE = set()

    def tearDown(self):
        (verify.ROOT, verify.SNAPSHOT_DIR, verify.MANIFEST_PATH, verify.TARGET_FILES,
         verify._UNIVERSE_CACHE) = self._orig
        self.tmp.cleanup()

    def _write(self, rel: str, doc: dict):
        p = self.root / "research" / "data" / "snapshots" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")

    def test_legacy_files_do_not_fail(self):
        self._write("2026-12-07/1600_KR_CLOSE.json", {"timestamp_kst": "2026-12-07T16:00:00+09:00", "market": "KR_CLOSE", "quotes": {}})
        out = verify.inspect_snapshots()
        self.assertEqual(out["legacy_v1_count"], 1)
        self.assertEqual(out["errors"], [])
        self.assertTrue(out["v3_count"] == 0)

    def test_invalid_v3_snapshot_fails(self):
        self._write("2027-01-04/0900_KR_REGULAR.json", {"schema_version": "v3", "market": "KR_REGULAR"})
        out = verify.inspect_snapshots()
        self.assertTrue(out["errors"])
        self.assertEqual(out["v3_valid_count"], 0)
        self.assertEqual(len(out["invalid"]), 1)

    def test_valid_v3_snapshot_passes(self):
        snap = snapshot_writer.build_snapshot(
            market="KR_REGULAR", indices=_indices(), quotes=_quotes(),
            captured_at=_dt(2027, 1, 4, 9, 2),
        )
        self._write("2027-01-04/0900_KR_REGULAR.json", snap)
        out = verify.inspect_snapshots()
        self.assertEqual(out["errors"], [])
        self.assertEqual(out["v3_valid_count"], 1)
        self.assertEqual(out["latest_benchmark"]["ew50_return"], snap["benchmark"]["ew50_return"])

    def test_v3_dated_legacy_file_is_error(self):
        self._write("2027-01-04/0900_KR_REGULAR.json", {"market": "KR_REGULAR", "quotes": {}})
        out = verify.inspect_snapshots()
        self.assertTrue(any("legacy_v1" in e for e in out["errors"]))

    def test_overall_ok_false_when_snapshot_fails(self):
        """버그 수정 확인: snapshots_valid FAIL 이면 overall_ok 도 False."""
        self._write("2027-01-04/0900_KR_REGULAR.json", {"schema_version": "v3", "market": "KR_REGULAR"})
        verify.TARGET_FILES = []
        manifest = verify.build_manifest(_dt(2027, 1, 4, 10, 0))
        self.assertFalse(manifest["checks"]["snapshots_valid"]["ok"])
        self.assertFalse(manifest["overall_ok"])

    def test_overall_ok_true_for_clean_legacy_only(self):
        self._write("2026-12-07/1600_KR_CLOSE.json", {"timestamp_kst": "2026-12-07T16:00:00+09:00", "market": "KR_CLOSE", "quotes": {}})
        verify.TARGET_FILES = []
        manifest = verify.build_manifest(_dt(2027, 1, 4, 10, 0))
        self.assertTrue(manifest["checks"]["snapshots_valid"]["ok"])
        self.assertTrue(manifest["overall_ok"])

    def test_v3_record_conformance(self):
        path = self.root / "research" / "data" / "research_log.jsonl"
        rows = [
            # V3 이전 레코드 — 필드 없어도 무방
            {"timestamp_kst": "2026-12-18T10:00:00+09:00", "market": "KR_REGULAR", "picks": [{"ticker": "005930"}]},
            # V3 레코드 — slot_id·ew50 있음 → 통과
            {"timestamp_kst": "2027-01-04T09:02:00+09:00", "market": "KR_REGULAR", "slot_id": "2027-01-04T09:00+09:00",
             "ew50_return": 0.25, "picks": [{"ticker": "005930"}]},
            # V3 레코드 — 필드 누락 → FAIL
            {"timestamp_kst": "2027-01-04T10:01:00+09:00", "market": "KR_REGULAR", "picks": [{"ticker": "005930"}]},
        ]
        path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
        verify.TARGET_FILES = ["research/data/research_log.jsonl"]
        out = verify.check_v3_records()
        self.assertFalse(out["ok"])
        self.assertEqual(out["v3_records"], 2)
        self.assertEqual(out["missing_slot_id_count"], 1)
        self.assertEqual(out["missing_benchmark_count"], 1)

    def test_v3_arm_log_ok_record_requires_benchmark(self):
        path = self.root / "research" / "data" / "openai_gpt54mini_log.jsonl"
        rows = [
            {"timestamp_kst": "2027-01-04T09:02:00+09:00", "status": "ok", "slot_id": "2027-01-04T09:00+09:00",
             "ew50_return": 0.1},
            {"timestamp_kst": "2027-01-04T10:02:00+09:00", "status": "error", "stage": "api",
             "slot_id": "2027-01-04T10:00+09:00"},   # 오류 레코드는 벤치마크 불필요
        ]
        path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
        verify.TARGET_FILES = ["research/data/openai_gpt54mini_log.jsonl"]
        out = verify.check_v3_records()
        self.assertTrue(out["ok"], out)


# ---------------------------------------------------------------- eval_common
class TestEvalCommon(unittest.TestCase):
    def test_classify_action(self):
        self.assertEqual(eval_common.classify_action("매수(분할)"), "buy")
        self.assertEqual(eval_common.classify_action("매수"), "buy")
        self.assertEqual(eval_common.classify_action("강한 매수"), "buy")
        self.assertEqual(eval_common.classify_action("관망"), "hold")
        self.assertEqual(eval_common.classify_action("보유"), "hold")
        self.assertEqual(eval_common.classify_action("관심"), "hold")
        self.assertEqual(eval_common.classify_action("매도"), "hold")
        self.assertIsNone(eval_common.classify_action(""))

    def test_rule_violations_chase_buy_all_arms(self):
        picks = [
            {"ticker": "A", "action": "매수(분할)", "day_change_pct_at_recommendation": 4.0},
            {"ticker": "B", "action": "매수(분할)", "day_change_pct_at_recommendation": 3.99},
            {"ticker": "C", "action": "관망", "day_change_pct_at_recommendation": 7.0},     # 관망은 위반 아님
            {"ticker": "D", "action": "강한 매수", "change_pct": 5.2},                      # Arm 0 신호 형식
        ]
        s = eval_common.rule_violation_summary(picks)
        self.assertEqual(s["n_buy"], 3)
        self.assertEqual(s["n_hold"], 1)
        self.assertEqual(s["n_violations"], 2)
        self.assertEqual({v["ticker"] for v in s["violations"]}, {"A", "D"})
        self.assertAlmostEqual(s["violation_rate_pct"], 66.67, places=1)
        self.assertAlmostEqual(s["compliance_rate_pct"], 33.33, places=1)

    def test_rule_violations_from_quotes(self):
        picks = [{"ticker": "A", "action": "매수(분할)"}]
        quotes = {"A": {"change_pct": 4.5}}
        self.assertEqual(eval_common.rule_violation_summary(picks, quotes)["n_violations"], 1)

    def test_hold_accounting_definition(self):
        outcomes = [
            {"side": "buy", "return_pct": 0.50},    # 방향 적중, 실수익 적중(>0.2)
            {"side": "buy", "return_pct": 0.10},    # 방향 적중, 실수익 미달
            {"side": "buy", "return_pct": -0.30},   # 실패
            {"side": "hold", "return_pct": -0.40},  # 방향 적중(≤0), 관망 방어
            {"side": "hold", "return_pct": 0.30},   # 방향 실패
        ]
        a = eval_common.hold_accounting(outcomes, cost_pct=0.20)
        self.assertEqual(a["n_picks"], 5)
        self.assertEqual(a["n_buy"], 3)
        self.assertEqual(a["n_hold"], 2)
        self.assertAlmostEqual(a["cash_weight_pct"], 40.0)
        self.assertEqual(a["direction_denominator"], 5)
        self.assertEqual(a["direction_hits"], 3)          # buy>0: 2건, hold<=0: 1건
        self.assertAlmostEqual(a["direction_accuracy_pct"], 60.0)
        self.assertEqual(a["net_hit_denominator"], 3)      # 매수만
        self.assertEqual(a["net_hits"], 1)
        self.assertAlmostEqual(a["net_hit_rate_pct"], 33.33, places=2)
        self.assertEqual(a["hold_defense_hits"], 1)
        self.assertAlmostEqual(a["hold_defense_rate_pct"], 50.0)
        # 포트폴리오: (0.50-0.2)+(0.10-0.2)+(-0.30-0.2)+0.0+0.0 = -0.30 /5 = -0.06%
        self.assertAlmostEqual(a["portfolio_return_pct"], -0.06, places=4)

    def test_hold_is_cash_even_without_outcome(self):
        outcomes = [{"side": "buy", "return_pct": 1.0}, {"side": "hold", "return_pct": None}]
        a = eval_common.hold_accounting(outcomes)
        # 매수 (1.0-0.2) + 관망 0.0 → 0.8/2 = 0.4%
        self.assertAlmostEqual(a["portfolio_return_pct"], 0.4, places=4)
        self.assertEqual(a["cash_weight_pct"], 50.0)

    def test_evaluate_round_combines(self):
        picks = [
            {"ticker": "A", "action": "매수(분할)", "day_change_pct_at_recommendation": 1.0},
            {"ticker": "B", "action": "관망", "day_change_pct_at_recommendation": 0.5},
        ]
        r = eval_common.evaluate_round(picks, returns_pct={"A": 0.5, "B": -0.2}, arm="T1", slot_id="2027-01-04T09:00+09:00")
        self.assertEqual(r["violations"]["n_violations"], 0)
        self.assertEqual(r["accounting"]["n_buy"], 1)
        self.assertEqual(r["accounting"]["direction_hits"], 2)
        self.assertEqual(r["picks"][0]["side"], "buy")

    def test_format_status_standardization(self):
        self.assertEqual(eval_common.format_status({"status": "ok"}), "ok")
        self.assertEqual(eval_common.format_status({"status": "invalid"}), "invalid")
        self.assertEqual(eval_common.format_status({"status": "parse_error"}), "parse_error")
        self.assertEqual(eval_common.format_status({"status": "error", "stage": "validate"}), "invalid")
        self.assertEqual(eval_common.format_status({"status": "error", "stage": "api"}), "error")
        # 폴리(research_log) 레코드 — status 필드 없음
        self.assertEqual(eval_common.format_status({"picks": [{"ticker": "005930"}]}, arm="polly"), "ok")
        self.assertEqual(eval_common.format_status({"picks": []}, arm="polly"), "missing")

    def test_format_failure_summary(self):
        recs = [{"status": "ok"}, {"status": "invalid"}, {"status": "parse_error"},
                {"status": "error", "stage": "validate"}, {"status": "error", "stage": "collect"}]
        s = eval_common.format_failure_summary(recs)
        self.assertEqual(s["counts"]["ok"], 1)
        self.assertEqual(s["counts"]["invalid"], 2)     # invalid + validate-error
        self.assertEqual(s["counts"]["parse_error"], 1)
        self.assertEqual(s["counts"]["error"], 1)       # transport error
        self.assertEqual(s["format_failure"], 3)
        self.assertAlmostEqual(s["format_failure_rate_pct"], 60.0)


# ---------------------------------------------------------------- experiment scripts emit V3 fields
class TestExperimentRecordsCarryV3Fields(unittest.TestCase):
    def test_openai_dry_run_preview_has_slot_and_benchmark(self):
        with tempfile.TemporaryDirectory() as td:
            preview = Path(td) / "preview.json"
            log = Path(td) / "log.jsonl"
            env = dict(os.environ)
            try:
                os.environ.pop("OPENAI_API_KEY", None)
                out = io.StringIO()
                with redirect_stdout(out), redirect_stderr(io.StringIO()):
                    code = roe.main(["--dry-run", "--fixture", str(FIXTURE),
                                     "--preview-path", str(preview), "--log-path", str(log)])
                self.assertEqual(code, 0)
                doc = json.loads(preview.read_text(encoding="utf-8"))
                self.assertTrue(slot_utils.is_valid_slot_id(doc["slot_id"]))
                self.assertIn(doc["slot_status"], ("canonical", "ad_hoc"))
                self.assertIsInstance(doc["benchmark"]["ew50_return"], float)
                self.assertEqual(doc["ew50_return"], doc["benchmark"]["ew50_return"])
                self.assertEqual(doc["benchmark"]["ew50_n"], 50)
                self.assertIsNotNone(doc["kospi_change_pct"])
                self.assertIn("breadth_up_pct", doc["regime"])
                self.assertEqual(doc["regime"]["n_quotes"], 50)
            finally:
                os.environ.clear()
                os.environ.update(env)

    def test_local_replay_record_inherits_source_slot_and_benchmark(self):
        source = {
            "run_id": "20270104T090200+0900-gpt-5.4-mini",
            "timestamp_kst": "2027-01-04T09:02:00+09:00",
            "slot_id": "2027-01-04T09:00+09:00",
            "model": "gpt-5.4-mini",
            "quotes": {"005930": {"price": 191100, "change_pct": 1.0}, "000660": {"price": 1222000, "change_pct": -0.5}},
            "indices": {"KOSPI": {"level": 5150.48, "change_pct": -0.06}},
            "system_prompt": "sys",
            "user_prompt": "usr",
            "hashes": {"prompt_sha256": "x" * 64},
        }
        call = {"ok": True, "response": {"choices": [{"message": {"content": "{\"picks\":[]}"}, "finish_reason": "stop"}],
                                          "usage": {"completion_tokens": 10}}, "latency_ms": 1000, "effective_payload": {}}
        rec = rlr.build_record(
            now=_dt(2027, 1, 4, 19, 0), model="qwen2.5:14b", base_url="http://localhost:11434/v1",
            source=source, call=call, parsed=None, parse_error=None, parse_strategy=None,
            content="", validation=(False, ["x"], []), context_window=8192,
            temperature=0.0, seed=42, max_tokens=2000, response_format=None,
        )
        self.assertEqual(rec["slot_id"], "2027-01-04T09:00+09:00")
        self.assertEqual(rec["source_slot_id"], "2027-01-04T09:00+09:00")
        self.assertAlmostEqual(rec["benchmark"]["ew50_return"], 0.25, places=3)
        self.assertEqual(rec["ew50_return"], rec["benchmark"]["ew50_return"])
        self.assertIn("breadth_up_pct", rec["regime"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
