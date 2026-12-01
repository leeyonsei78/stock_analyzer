# Live Forward Experiment Protocol (Pre-registration)

- **Experiment Start Date**: 2026-12-01 08:00 KST (Full Paired Run from 09:00 KST)
- **Target Minimum Horizon**: 30–60 Trading Days (2026-12-01 ~ 2027-02)
- **Prompt Version**: `v2-alpha-filter` (`prompts/v2-alpha-filter.md`)

## 1. Research Questions
1. Can an LLM-based selection system outperform a deterministic rule-based quantitative system (`leeyonsei78/stock-monitor`: investor flow 30% + technical indicators 70%) when executed simultaneously at fixed hourly timestamps on an identical universe?
2. How much does **agentic autonomy** add on top of a single frozen LLM call? (Treatment 1 `LLM-Fixed-API` vs Treatment 2 `Autonomous-Agent`, same universe, same timestamps, same rule prompt)
3. Does the advantage differ across evaluation horizons (1-hour intraday, 1-trading-day close, 3-trading-day close) and market regimes (bull, sideways, bear)?
4. How much of the performance difference stems from **selection alpha within an identical universe** (Track B: fixed 50 tickers) versus **cross-market context expansion** (Track A: full market)?

## 2. Experimental Arms (3-Arm Design)

세 개의 독립 실행 주체(Arm)를 **같은 시각·같은 유니버스·같은 규칙**으로 돌려 비교한다.

### Arm 0 — Control (`Quant-Baseline`): `leeyonsei78/stock-monitor`
- 결정론적 룰 기반 퀀트(투자자 수급 30% + 기술적 지표 70%). LLM 미사용.
- 평일 `09:00–15:00 KST` 정시에 `workflow_dispatch`로 동시 트리거.
- 평가: ① **고정 50종목 부분집합**(Treatment 1·2 Track B와 1:1 비교) ② **전체 동적 스캔**(50 워치리스트 + 거래량 상위 스캔, Treatment 2 Track A와 비교).

### Arm 1 — Treatment 1 (`LLM-Fixed-API`, model = `gpt-5.4-mini`)
- **재현성 기준선(Reproducibility Baseline)**: 모델 ID·파라미터·프롬프트·입력이 전부 공개·고정된 **단일 API 호출 1회**.
- 고정 파라미터(동결): `model="gpt-5.4-mini"`, `temperature=0.0`, `seed=42` (**2026-12-01 첫 실측 run `#46560659958`에서 `temperature=0.0` 및 `seed=42` 모두 공식 지원·무조정 확인, 1회 사용량 5,672 tokens**), `response_format={"type": "json_object"}`, `max_completion_tokens=2000`.
- 고정 프롬프트: `prompts/v2-alpha-filter.md` **원문을 시스템 프롬프트에 그대로 포함**. 프롬프트 파일이 바뀌면 해시가 바뀌므로 드리프트가 로그에서 즉시 드러난다.
- 고정 입력(스냅샷, 매 실행 시각 기준): ① `universe_50.json` 50종목 시세(현재가·당일 등락률·시가/고가/저가·거래량·거래대금) ② KOSPI·KOSDAQ 지수 ③ 당일 증시 뉴스 헤드라인(네이버 종목 뉴스 + 한국경제/연합뉴스 RSS).
- **웹 검색·도구 호출·다단계 추론 없음.** 입력 스냅샷 외의 정보는 사용하지 않는다(이 점이 Arm 2와의 처치 차이).
- 유니버스: **Track B(고정 50종목)** 만. → 3파전 비교는 Track B에서 성립한다.
- 구현: `research/run_openai_experiment.py`, 로그: `research/data/openai_gpt54mini_log.jsonl`.
- 실행: 평일 `09:00–15:00 KST` 정시(GitHub Actions `.github/workflows/openai_experiment.yml` 및 정시 `workflow_dispatch` 동시 트리거).

### Arm 2 — Treatment 2 (`Autonomous-Agent`, Black-box Commercial Agent)
- 실시간 웹 검색·뉴스 맥락 수집·다단계 추론을 **자율적으로** 수행하는 상용 에이전트 시스템(모델·검색 전략·내부 프롬프트는 블랙박스).
- 입력 범위: **Track A(전체 시장 자유 탐색)** + **Track B(고정 50종목)** 이중 기록.
- 평가: Arm 1과 동일한 5종목·동일 규칙 프롬프트로 같은 정시에 실행. Arm 2의 우위(있다면)는 "단일 API 호출 대비 자율 탐색·다단계 추론의 기여분"으로 해석한다.

### 비교 설계 (Paired Design)

| 비교 | Control | T1 `LLM-Fixed-API` | T2 `Autonomous-Agent` | 표본 |
| --- | --- | --- | --- | --- |
| **Track B (고정 50종목)** — 3파전 | 50종목 부분집합 | 50종목 | 50종목 (Track B) | 주 비교 |
| **Track A (전체 시장)** — 2파전 | 전체 동적 스캔 | — | 전체 시장 | 보조 비교 |

- 세 Arm 모두 **동일 정시·동일 유니버스·동일 규칙 프롬프트**를 사용하고, 픽은 실행 시각 이전에 확정·기록되어 look-ahead bias를 차단한다.
- Arm 간 우열은 부호·유의성(paired test)뿐 아니라 **입력 정보량 차이**로도 보고한다(스냅샷 전용 vs 실시간 웹 검색).

### Market Benchmarks
- KOSPI (`KS11`), KOSDAQ (`KQ11`), S&P 500 (`^GSPC`), NASDAQ (`^IXIC`).

## 3. Evaluation Metrics & Guardrails (Fixed Before Data Accumulation)
- **Prompt & Parameter Freeze Policy (Anti-Version Drift)**: 동결 프로토콜 프롬프트(`v2-alpha-filter`)와 Arm 1의 파라미터(`gpt-5.4-mini`, `temperature=0.0`, `seed=42`, `response_format=json_object`)는 1차 평가 기간 동안 변경하지 않는다. 규칙·파라미터 변경은 별도 ablation arm(`v3+`)으로 분리해 기록한다.
- **Horizon Priority**: Primary performance evaluation relies on **1-trading-day and 3-trading-day closing returns net of transaction costs** (to avoid intraday slippage and turnover distortion); 1-hour checkpoints serve as a secondary signal-responsiveness metric.
- **Portfolio vs. Directional Accounting**:
  - *Strict Directional Accuracy*: Percentage of picks achieving strictly positive return (`> 0.00%`) for `매수(분할)` or non-positive (`<= 0.00%`) for `관망`; flat (`0.00%`) counts as a miss.
  - *Portfolio Return Accounting*: `관망` (Hold/Cash) positions contribute `0.00%` return (no market exposure) when computing portfolio return, Sharpe ratio, and MDD.
- **Transaction-Cost-Adjusted Hit Rate**: Return exceeding round-trip friction threshold (`> +0.20%` for KR equities).
- **Benchmark-Adjusted Excess Return (Alpha)**: `Portfolio Mean Return - Market Index Return` over the exact same window.
- **Corporate Action & Halt Handling**: If a ticker in `universe_50.json` is halted, delisted, or merged during the horizon, its return is frozen at the last traded close (0% during halt) and documented in the daily log rather than silently dropped.
- **Rule-Violation Accounting (Arm 1)**: Arm 1 응답은 자동 검증한다(5종목 정확성, 유니버스 내 코드만, `매수(분할)`/`관망` 값). 추격매수 필터(`+4%` 이상 종목의 신규 매수 금지) 위반은 **픽을 버리지 않고 `validation.rule_violations`에 기록**해 규칙 준수율(compliance rate)을 별도 지표로 보고한다.
- **Multi-Horizon Verification**:
  - `1h`: Next hourly checkpoint (`10:00–16:00 KST` for KR; `22:00–06:00 KST` for US).
  - `1d`: Next trading day's official closing price.
  - `3d`: 3rd trading day's official closing price.
- **Risk-Adjusted & Weekly Metrics**: Sharpe ratio, Maximum Drawdown (MDD), and weekly regime-stratified summaries (`📊-주간-주식-실험-성적표`).

## 4. Reproducibility & Integrity Guarantees

### 4.1 Deterministic Replay (Arm 1)
- Arm 1은 `temperature=0.0`(+지원 시 `seed=42`)으로 **결정론 파라미터를 고정**하고, 요청값과 실제 전송값을 로그의 `determinism` 필드에 모두 남긴다(모델이 파라미터를 거부해 생략한 경우 `parameter_adjustments`에 사유 기록).
- 매 실행마다 로그 1줄에 다음을 **전문(full text)** 으로 남긴다:
  - `system_prompt`, `user_prompt` — 실제 전송한 입력 전체(50종목 시세 요약·지수·당일 뉴스 헤드라인 원문 포함)
  - `raw_response`, `usage` — API 응답 원문과 토큰 사용량
  - `parameters_effective`, `hashes.prompt_sha256`(system+user), `hashes.system_prompt_sha256`, `hashes.rules_sha256`, `hashes.universe_sha256`
- 따라서 **같은 입력 스냅샷을 재주입하면 같은 결과를 재현·검증**할 수 있다:
  ```
  python research/run_openai_experiment.py --replay                      # 마지막 정상 레코드 재주입
  python research/run_openai_experiment.py --replay-run-id <run_id>      # 특정 회차 재주입
  ```
  replay 결과는 `replay.of_run_id`, `replay.identical_picks_in_order`, `replay.same_prompt_sha256` 로 기록되어 일치·불일치가 데이터로 남는다.
- 추가로 `--dry-run`은 API 키 없이 수집·프롬프트 조립까지만 실행하고 연구 로그를 오염시키지 않는다(`data/dry_run/last_payload.json`).

### 4.2 Audit Trail
- 모든 실행 기록은 정확한 KST 타임스탬프, 지수 수준, 모델·파라미터, 프롬프트 해시, 입력 요약을 담는다.
- Arm 1: `research/data/openai_gpt54mini_log.jsonl` (성공·실패 모두 `status` 필드로 기록).
- Arm 2 / Arm 0 공통: `data/research_log.jsonl` + `stock-monitor` GitHub Actions run URL.
- Daily snapshots are committed to `leeyonsei78/stock_analyzer` (`main`) at market close (`16:00 KST` / `06:00 KST`), establishing an immutable public Git timestamp trail against look-ahead bias or post-hoc p-hacking.
