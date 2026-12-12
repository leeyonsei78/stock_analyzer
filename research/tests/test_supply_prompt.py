"""장중 수급 가집계가 프롬프트·로그에 들어가는 방식 테스트 (2026-12-12 추가).

고정하는 것
  1) 가집계가 있으면 사용자 프롬프트에 `## 장중 외국인·기관 수급 가집계` 섹션이 생기고,
     종목은 **코드 오름차순**으로 고정되며 커버리지(가집계 N/M종목)가 명시된다 → 프롬프트 결정성.
  2) 가집계가 없으면 "미제공" 한 줄로 고정된다(같은 조건 재실행 시 같은 해시).
  3) 로그/미리보기에 `experiment_phase`, `prompt_template_version`, `supply`(종목별),
     `supply_data`(메타)가 남고, `--no-supply`면 `disabled_by_flag=True`.
  4) `--no-news`(순수 수치 조건)에도 가집계는 수치 데이터로 포함된다.
  5) 규칙 스냅샷(v2-alpha-filter.md)은 건드리지 않는다(hash 그대로).

실행: python -m unittest discover -s research/tests -v
"""
from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
RESEARCH_DIR = TESTS_DIR.parent
FIXTURE = TESTS_DIR / "fixtures" / "market_snapshot_sample.json"

_spec = importlib.util.spec_from_file_location("run_openai_experiment", RESEARCH_DIR / "run_openai_experiment.py")
roe = importlib.util.module_from_spec(_spec)
sys.modules["run_openai_experiment"] = roe
_spec.loader.exec_module(roe)  # type: ignore[union-attr]

KST_NOW = roe.kst_now().replace(year=2026, month=12, day=14, hour=10, minute=5, second=0, microsecond=0)

SUPPLY = {
    "available": True,
    "reason": None,
    "stocks": {
        "005930": {"foreign": 12500, "institution": -3400, "sum": 9100},
        "000660": {"foreign": -800, "institution": 2200, "sum": 1400},
    },
    "coverage": 2,
    "total": 50,
    "slot": "13:20",
    "fetched_at_kst": "2026-12-14T13:22:00+09:00",
    "token_source": "issued",
    "errors": [],
}


class TestSupplyPrompt(unittest.TestCase):
    def setUp(self):
        self.universe = roe.load_universe()
        self.fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))

    def _prompts(self, supply, include_news=True):
        return roe.build_prompts(
            self.universe, self.fixture["quotes"], self.fixture["indices"],
            self.fixture["news"] if include_news else [], KST_NOW,
            include_news=include_news, supply=supply,
        )

    def test_supply_section_rendered_sorted(self):
        system, user = self._prompts(SUPPLY)
        self.assertIn("## 장중 외국인·기관 수급 가집계 (KIS 추정, 잠정치 — 13:20)", user)
        self.assertIn("가집계 2/50종목", user)
        idx_005930 = user.find("005930 | 삼성전자 | +12,500 | -3,400")
        idx_000660 = user.find("000660 | SK하이닉스 | -800 | +2,200")
        self.assertGreater(idx_005930, 0)
        self.assertGreater(idx_000660, 0)
        self.assertLess(idx_000660, idx_005930)   # 코드 오름차순(000660 < 005930)
        # 시스템 프롬프트가 가집계를 입력 범위에 포함하고, 잠정치임을 알려준다
        self.assertIn("수급 가집계", system)
        self.assertIn("잠정치", system)

    def test_missing_supply_renders_fixed_line(self):
        _, user = self._prompts(None)
        self.assertIn("— 미제공)", user)
        self.assertIn("가집계 미제공", user)

    def test_prompt_is_deterministic(self):
        a = self._prompts(SUPPLY)
        b = self._prompts(SUPPLY)
        self.assertEqual(a, b)

    def test_no_news_arm_keeps_supply(self):
        _, user = self._prompts(SUPPLY, include_news=False)
        self.assertIn("수급 가집계", user)
        self.assertIn("가집계 2/50종목", user)
        self.assertNotIn("## 당일 증시 뉴스 헤드라인", user)

    def test_rules_file_unchanged(self):
        # 규칙 스냅샷은 동결 — 프롬프트 템플릿만 바뀐다
        self.assertEqual(roe.PROMPT_VERSION, "v2-alpha-filter")
        self.assertEqual(roe.PROMPT_TEMPLATE_VERSION, "v2.1-provisional-supply")
        self.assertIn("{prompt_version} 원문", roe.SYSTEM_PROMPT_TEMPLATE)


class TestPhaseTag(unittest.TestCase):
    def test_phase_boundary(self):
        self.assertEqual(roe.experiment_phase(KST_NOW), roe.PHASE_V2)
        v1 = KST_NOW.replace(day=11)
        self.assertEqual(roe.experiment_phase(v1), roe.PHASE_V1)


class TestDryRunRecordFields(unittest.TestCase):
    def _run(self, extra_args):
        fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
        fixture["supply"] = SUPPLY
        with tempfile.TemporaryDirectory() as td:
            fx = Path(td) / "fixture.json"
            fx.write_text(json.dumps(fixture, ensure_ascii=False), encoding="utf-8")
            preview = Path(td) / "preview.json"
            code = roe.main([
                "--fixture", str(fx), "--dry-run",
                "--preview-path", str(preview),
                "--log-path", str(Path(td) / "log.jsonl"),
                *extra_args,
            ])
            self.assertEqual(code, 0)
            return json.loads(preview.read_text(encoding="utf-8"))

    def test_preview_includes_supply_and_phase(self):
        prev = self._run([])
        self.assertTrue(prev["input_summary"]["supply_data_included"])
        self.assertEqual(prev["input_summary"]["supply_coverage"], 2)
        self.assertEqual(prev["input_summary"]["supply_slot"], "13:20")
        self.assertIn("005930", prev["supply"]["stocks"])
        self.assertIn(prev["experiment_phase"], (roe.PHASE_V1, roe.PHASE_V2))
        self.assertEqual(prev["prompt_template_version"], "v2.1-provisional-supply")

    def test_no_supply_flag_marks_disabled(self):
        prev = self._run(["--no-supply"])
        self.assertFalse(prev["input_summary"]["supply_data_included"])
        self.assertEqual(prev["input_summary"]["supply_reason"], "disabled_by_flag (--no-supply)")
        self.assertIn("가집계 미제공", prev["user_prompt"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
