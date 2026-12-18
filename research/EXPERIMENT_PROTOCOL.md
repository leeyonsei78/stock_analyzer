> **V3 전환 안내 (2026-12-19)**: 이 문서는 2026년 12월 01일~19일 **파일럿·개발 검증 구간(V1/V2)**의 프로토콜입니다.
> 2026년 12월은 확증 표본에서 분리해 보관하고, **2027년 첫 거래일(2027-01-04)부터의 본 논문용 60거래일 실험은 `EXPERIMENT_PROTOCOL_V3.md`** 를 따른다
> (슬롯 ID `slot_id` · EW-50 벤치마크 · 공식 종가/NXT 분리 스냅샷 · 전 arm 공통 평가 회계 · V3-Baseline/V3-Alpha 분리).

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

### Arm 1-L — Local Replay (`T1-Local-OpenWeight`, 집 PC 로컬 LLM)
- **모델 교체 효과만 분리하는 부속 arm**: Arm 1이 실제 전송한 **system/user 프롬프트 원문**(`research/data/openai_gpt54mini_log.jsonl`의 `system_prompt`·`user_prompt`)을 그대로 읽어 집 PC의 OpenAI 호환 로컬 엔드포인트(Ollama 등)에서 돌린다. 대상 모델은 open-weight 14B(기본 `qwen2.5:14b`, 필요 시 `exaone3.5:7.8b` 등)이며 모델 ID는 레코드마다 남는다.
- **Look-ahead 차단**: 이 arm은 시세를 새로 수집하지 않는다. 입력은 Arm 1 실행 시점 스냅샷과 바이트 단위로 동일하며(`prompt_sha256` = `prompt_sha256_recomputed`), 사후에 실행해도 미래 정보가 섞이지 않는다. 단 이 arm의 결과는 "그 시각에 로컬 모델이 실시간으로 냈다"는 실전 성과가 아니라 **동일 입력에 대한 모델 교체 효과(model-swap effect)** 로만 해석한다. 실시간 성과 주장은 Arm 1·2의 전향 기록으로만 한다.
- 고정 파라미터: `temperature=0.0`, `seed=42`, `max_tokens=2000`(Arm 1과 동일). 서버가 특정 파라미터를 거부하면 `parameter_adjustments`에 사유를 남기고 나머지로 계속한다.
- **컨텍스트 무결성**: 프롬프트가 약 5,000토큰이므로 로컬 모델 컨텍스트(≥8,192 권장)가 이를 덮어야 한다. 스크립트는 실행 전 컨텍스트 길이를 확인해 부족하면 **실행을 중단**한다(잘린 입력으로 만든 비교는 무효).
- 로그: `research/data/local_llm_log.jsonl`, 스키마 `local_llm_replay/1`, arm 라벨 `T1-Local-OpenWeight`, track `B-Fixed50`.
- 중복 방지: `(source_run_id, model)` 조합으로 자동 skip → 같은 스냅샷을 여러 번 세지 않는다. 모델을 바꾸면 별도 레코드가 쌓인다(`--force`는 명시적 재실행).
- 형식 실패 구분: 코드펜스·앞뒤 설명·잘린 JSON도 파싱을 시도하되 `parse_strategy`·`parse_error`·`status`(`ok`/`invalid`/`parse_error`)로 남겨 **형식 실패율**과 **선택 성과**를 분리 보고한다. 규칙 위반(`+4%` 추격매수 등)은 T1과 동일하게 `rule_violations`에 기록하고 픽을 버리지 않는다.
- 구현: `research/run_local_replay.py` (표준 라이브러리만), 실행 안내: `research/LOCAL_REPLAY_GUIDE.md`.
- 실행: 집 PC에서 매일 저녁 1회 배치 `python research/run_local_replay.py --json-schema --git-push`.
- **출력 형식 강제(2026-12-03 개정, Arm 1-L 한정)**: 처음에는 Arm 1과 같은 `response_format={"type":"json_object"}`로 돌렸으나, 이 모드는 "유효한 JSON"만 보장하고 키 구조는 보장하지 않아 `qwen2.5:14b`가 `picks` 대신 `selected_stocks`·`종목들` 같은 키를 생성했고 2026-12-03 실행분이 뉴스 포함 3/9·뉴스 제외 7/7 형식 실패했다. 이에 **프롬프트(system/user)는 바이트 단위로 동결한 채**, 서버 측 `response_format={"type":"json_schema"}`(프롬프트 `[출력 스키마]`와 1:1: `market_view` + `picks` 정확히 5개, `action` enum, `rank`·`confidence` 범위)로 **출력 뼈대만** 강제한다. Arm 1(`gpt-5.4-mini`)의 `json_object`는 그대로 두므로 Arm 1 대 Arm 1-L 비교에서 모델 외 차이는 이 항목 하나로 한정되며, 레코드마다 `response_format_mode`(`json_object`/`json_schema`/`json_schema->json_object` 폴백)로 구분해 집계할 수 있다. 형식 실패율 비교 시 `json_object` 구간(2026-12-01~12-03)과 `json_schema` 구간(2026-12-03 저녁~)을 나누어 보고한다.

### 비교 설계 (Paired Design)

| 비교 | Control | T1 `LLM-Fixed-API` | T2 `Autonomous-Agent` | T1-L `Local-OpenWeight` | 표본 |
| --- | --- | --- | --- | --- | --- |
| **Track B (고정 50종목)** — 3파전 | 50종목 부분집합 | 50종목 | 50종목 (Track B) | — | 주 비교 |
| **Track B (고정 50종목)** — 모델 교체 | — | 50종목 (T1) | — | 50종목 (동일 프롬프트 재주입) | 부속 비교 |
| **Track A (전체 시장)** — 2파전 | 전체 동적 스캔 | — | 전체 시장 | — | 보조 비교 |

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
- **Format-Failure Accounting (Arm 1-L)**: 로컬 모델은 출력 형식이 흔들릴 수 있으므로 `status`(`ok`/`invalid`/`parse_error`)와 `parse_strategy`를 그대로 보고한다. 형식 실패 건은 픽을 임의 보정하지 않으며, 형식 실패율을 선택 성과와 분리해 함께 보고한다(형식 실패를 성과 실패로도, 성공으로도 세지 않는다).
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

### 4.2 Local Replay (Arm 1-L)
- Arm 1 로그의 프롬프트 원문을 재사용하므로, 로컬 모델 비교는 **입력이 동일한 조건**에서 이루어진다(수집 없음 → look-ahead 0).
- 레코드마다 `source_run_id`(원본 스냅샷), `prompt_sha256`/`prompt_sha256_recomputed`, `model`/`model_reported`, `context_window`, `latency_ms`, `tokens_per_sec`, `usage`, `parameter_adjustments`를 남긴다.
- 실행은 일 1회 저녁 배치이며, 스냅샷 시각과 로컬 실행 시각의 차이는 `timestamp_kst`(실행)와 `source_timestamp_kst`(스냅샷)로 분리 기록된다.
- 재현: `(source_run_id, model)` 단위로 이미 실행된 조합은 자동 skip. 같은 스냅샷을 다시 돌리려면 `--force`.

### 4.3 Audit Trail
- 모든 실행 기록은 정확한 KST 타임스탬프, 지수 수준, 모델·파라미터, 프롬프트 해시, 입력 요약을 담는다.
- Arm 1: `research/data/openai_gpt54mini_log.jsonl` (성공·실패 모두 `status` 필드로 기록).
- Arm 1-L: `research/data/local_llm_log.jsonl` (성공·형식 실패 모두 `status` 필드로 기록).
- Arm 2 / Arm 0 공통: `data/research_log.jsonl` + `stock-monitor` GitHub Actions run URL.
- Daily snapshots are committed to `leeyonsei78/stock_analyzer` (`main`) at market close (`16:00 KST` / `06:00 KST`), establishing an immutable public Git timestamp trail against look-ahead bias or post-hoc p-hacking.

## 5. Controlled Baseline vs. Treatment Variables (통제 조건과 실험 변인의 명문화)

학술 논문(SCIE/Scopus)으로서의 가치와 내적 타당성(Internal Validity)을 확보하기 위해, **동일하게 묶이는 통제 조건**과 **각 Arm 간 명확한 차이점(독립 변인)**을 엄격하게 구분한다.

### 5.1 동일 통제 조건 (Controlled Baseline Variables)
모든 Arm은 다음 5가지 기준을 완전히 동일하게 공유하여 "사과와 오렌지" 비교 논란을 사전에 차단한다:
1. **평가 유니버스 (Universe)**: `universe_50.json`에 사전 등록된 고정 50종목 (Track B). 시가총액·거래대금 상위 및 대표 섹터 고정군으로 동일 모집단 적용.
2. **선택 규격 (Selection Schema)**: 매 정시마다 정확히 5종목(매수(분할) 또는 관망) 선정.
3. **투자 원칙 규칙 (Investment Policy / Prompt)**: `v2-alpha-filter` 기준 동일 적용 (당일 +4% 이상 급등 종목 추격매수 금지, 분할매수 분산, 하락장 방어용 관망 허용).
4. **실행 시각 (Execution Timestamp)**: 평일 정시(`09:00–15:00 KST`) 동시 실행. 시장 데이터 수집 및 픽 확정이 사후가 아닌 해당 시각 이전에 이루어져 Look-ahead bias 차단.
5. **성과 검증 기준 (Evaluation Standard)**: 동일 기준가, 동일 사후 검증 시점(1시간 후, 1거래일 종가, 3거래일 종가), 동일 거래비용(왕복 0.20%), 동일 벤치마크(KOSPI/KOSDAQ 동시간 등락률).

### 5.2 실험 변인 및 정보 계층 (Information Hierarchy & Treatment Variables)
각 Arm이 창출하는 알파의 원인을 분리 규명하기 위해, **정보 입력 모달리티(Information Modality)**를 3단계로 명확히 정의한다:

| 구분 | Arm 0 (Quant Baseline) | Arm 1 (Fixed LLM API) | Arm 2 (Autonomous Agent) |
| --- | --- | --- | --- |
| **모델 주체** | 결정론적 룰 알고리즘 (`stock-monitor`) | `gpt-5.4-mini` (동결 파라미터) | 상용 자율 에이전트 (폴리) |
| **추론 방식** | 점수 산식 기반 정적 필터링 | 단일 API 호출 1회 (No tools, Temp=0.0) | 다단계 자율 탐색·교차 검증 루프 (Agentic loop) |
| **정보 입력 수준** | **Level 0 (순수 수치)**: 수급 30% + 보조지표 70% (뉴스 0%) | **Level 1 (정적 텍스트 스냅샷)**: 수치 + 정시 수집 헤드라인 텍스트 (단순 주입) | **Level 2 (능동 동적 탐색)**: 수치 + 장중 실시간 웹 검색 (동적 뉴스·외신·공시·수급 맥락) |
| **탐색 유니버스** | 고정 50종목 / 동적 스캔 | **고정 50종목 (Track B 전용)** | **고정 50종목 (Track B) + 전체 시장 (Track A)** |

---

## 6. Reviewer Defense & Modular Ablation Strategy (심사위원 지적 대응 및 모듈화 설계)

심사위원(Reviewer)이 제기할 수 있는 공정성·데이터 비대칭 시비를 사전에 차단하기 위해 **3단계 점진적 어블레이션(3-Tier Incremental Ablation)** 체계를 구축한다.

```
[ Step 1: 완전 대칭 순수 모델 비교 (Pure Model Comparison) ]
  - Arm 0 (Quant Baseline: 수치 100%) vs Arm 1-NoNews (LLM: 수치 100%, 뉴스 완전 제외)
  - 심사위원 지적: "Arm 1이 이긴 게 LLM 성능 덕분인가, 뉴스 정보 때문인가?"
  - 방어: 뉴스 블록을 완전히 제거한 프롬프트로 1:1 대칭 비교를 수행하여 '순수 모델링 추론 역량'만 증명.

[ Step 2: 정적 텍스트의 부가가치 (Text Alpha Analysis) ]
  - Arm 1-NoNews (수치만) vs Arm 1 (수치 + 정시 뉴스 헤드라인 50~80건)
  - 기여: "정량 수치에 단순 뉴스 헤드라인 텍스트를 결합했을 때 발생하는 한계 초과수익(Text Alpha)"을 정확히 계량.

[ Step 3: 능동적 자율 탐색의 한계 효용 (Agentic Search Alpha) ]
  - Arm 1 (정적 헤드라인 수동 주입) vs Arm 2 (자율 에이전트: 실시간 웹 검색, 외신, 장중 속보 심층 탐색)
  - 기여: 오늘처럼 젠슨 황 청문회나 CATL 급락 등 장중 돌발 뉴스 발생 시, 단순 헤드라인 수동 주입 대비 '능동적 검색·맥락 파악'이 리스크 방어(관망)와 초과수익에 미치는 차별적 기여도 증명.
  - 제외 안전장치: 심사위원이 외부 웹 검색의 가변성을 문제 삼을 경우, Step 1과 Step 2의 완전 통제된 실험 결과만 본문에 남기고 Step 3는 독립 토론(Discussion)이나 부록으로 분리하거나 제외 가능.
```

## 7. Comprehensive Reviewer Defense Matrix (심사위원 4대 공격 포인트 및 방어 매트릭스)

| 심사위원 예상 지적 | 공격 논리 | 연구 프로토콜 대응 및 방어 전략 |
| --- | --- | --- |
| **1. 데이터 비대칭 시비 (Data Asymmetry)** | "Arm 0(퀀트)은 수치만 봤는데 LLM/에이전트가 이긴 것은 뉴스 정보가 들어간 불공정 비교 아닌가?" | **Step 1 순수 수치 1:1 비교 제시**: `--no-news` 옵션으로 뉴스 0% 조건의 `Arm 1-NoNews`를 별도 대조군으로 운영. 수치만 준 1:1 결과를 먼저 제시하여 기본 모델 성능을 증명한 뒤, 뉴스는 Step 2에서 텍스트 부가가치로 분리 보고함. |
| **2. 상용 에이전트 블랙박스 및 재현성 시비** | "Arm 2(폴리)의 웹 검색과 내부 프롬프트는 비공개이며 웹 검색 결과는 시점마다 달라 재현이 불가능하다." | **모듈형 2단계 논문 분리 전략**: 논문의 핵심 척추(Core Results)는 100% 재현 가능한 `Arm 0 vs Arm 1`로 삼아 통과를 보장. Arm 2는 '독립 어블레이션 분석 절'로 배치하여 돌발 뉴스 정성 분석으로 다루되, 심사위원이 트집 잡을 시 해당 절만 부록(Appendix)으로 넘기거나 제외해도 본문 전체의 결론이 100% 보존됨. |
| **3. 회전율 및 슬리피지 실행 불가 시비** | "1시간마다 5종목씩 포트폴리오를 교체하면 거래세(0.18%)와 슬리피지로 인해 실전 운용이 불가능하다." | **학술적 신호 민감도 프로브 vs 포트폴리오 운용 이원화**: 1시간 단위 평가는 모델의 즉각적 시황 반응성(Signal Sensitivity)을 측정하기 위한 학술적 프로브(Probe)임을 명시. 실전 포트폴리오 성과는 1일 및 3일 종가 리밸런싱을 주 평가 잣대로 삼고, 왕복 0.20% 수수료 컷 실수익률로 평가함을 명문화함. |
| **4. 통계적 유의성 및 표본 크기 시비** | "관측 기간이 짧거나 종목 수가 적어 통계적 유의성(p-value)을 신뢰할 수 없다." | **대규모 전향적 페어드 표본(Paired Sample) 확보**: 평일 하루 7시간 × 5종목 = 매일 35개 관측치. 30거래일 누적 시 N = 1,050개, 60거래일 누적 시 N = 2,100개 확보. Paired t-test 및 Wilcoxon signed-rank test를 적용하기에 통계적 검정력(Power)이 충분함을 사전 등록함. |

## 8. Academic Suitability & Publication Strategy (학술 논문 투고 전략)

### 8.1 박사 학위 논문 연계성 (연세대 정보대학원 AI 핀테크 박사과정)
- **졸업 요건**: 학위논문 본심사 전 SSCI/SCIE 또는 Scopus 제1저자 1편 이상 게재.
- **적정성 판정**: **매우 적정 (Highly Suitable)**. 금융 퀀트와 최신 LLM/자율 에이전트의 비교, 정보 모달리티(정량 수치 vs 정성 텍스트)의 계층적 분해, 백테스팅이 아닌 실전 전향적 검증(Live Forward-testing)이라는 3대 요소가 결합되어 최상위 저널의 리뷰어들이 선호하는 독창성과 엄밀성을 완벽히 충족함.

### 8.2 데이터 축적 일정 (Timeline)
- **실험 시작일**: 2026-12-01 (완전 페어드 실행 개시)
- **1차 데이터 컷오프**: 2027년 1월 중순 (최소 30거래일, N ≥ 1,050)
- **2차 데이터 컷오프 (최종 투고본)**: 2027년 2월 초 (60거래일, N ≥ 2,100)

### 8.3 추천 타깃 저널 (Target Journals)
1. **IEEE Access (SCIE Q2, IF ~3.4)**
   - 선정 사유: 심사 주기가 4~6주로 매우 신속하여 박사 졸업 기한을 맞추기에 가장 안전함. 실증 실험 및 재현성 데이터가 풍부한 응용 AI 논문에 매우 호의적임.
2. **Expert Systems with Applications (ESWA, Elsevier, SCIE Q1, IF ~7.5)**
   - 선정 사유: 금융 AI, 텍스트 마이닝, 규칙 기반 전문가 시스템(Quant)과 LLM의 비교 연구를 매우 선호하는 최고 권위 저널. 어블레이션과 통제 조건이 엄격하여 리비전 통과 가능성이 매우 높음.
3. **Financial Innovation (Springer, SCIE/SSCI Q1, IF ~6.9)**
   - 선정 사유: AI 핀테크 전문 저널로 조대곤 교수 등 유관 분야 연구진이 주목하는 학술지. 자율 에이전트의 실시간 금융 의사결정 실증 주제에 대한 관심도가 극히 높음.

## 9. 평가 시점 정렬 및 시장 국면별(Regime-Dependent) 분석 원칙 (2026-12-05 추가)

1. **동일 평가 시점·지평 정렬 (Horizon & Snapshot Alignment)**:
   - 전통 퀀트(`stock-monitor`, 주간 1~3일 종가 누적)와 LLM/에이전트(`1h`·당일 마감·`1/3/5/10/20거래일` 종가)를 비교할 때, 특정 급락일(예: 2026-12-04 코스피 `-5.01%`) 마감 종가로 일괄 채점한 수치와 주간 상승장 신호가 섞인 수치를 직접 나란히 두지 않는다.
   - 본문 비교표는 반드시 **동일 발생일 × 동일 검증 지평(`1h`, `1d`, `3d`, `5d`, `10d`, `20d`)**이 일치하는 쌍(Matched Cohort)으로만 산출해 공정성을 보장한다.
2. **시장 국면별 강점 분리 (Regime-Stratified Analysis)**:
   - 전체 표본을 **① 평상시·상승 국면**과 **② 급락·패닉 국면**(예: 일간 지수 `-2%` 이하 또는 사이드카 발동일)으로 층화(Stratified)해 분석한다.
   - 가설: 평상시·추세 국면에서는 뉴스 잡음에 흔들리지 않는 전통 퀀트(수급·기술 지표)의 선별력이 안정적일 수 있으며, 급락·돌발 뉴스 국면에서는 맥락을 해석해 관망(`Hold`) 및 방어주 비중을 높이는 LLM/자율 에이전트의 하방 방어(Alpha) 우위가 두드러지는지 검증한다.


## 10. 데이터 무결성 및 사후 조작 방지 (Append-Only · 원시 스냅샷 · SHA-256 매니페스트) (2026-12-07 추가)

논문 투고 시 "실험 로그를 나중에 손댄 것이 아닌가"라는 의심을 데이터로 반박하기 위한 장치다.
원칙은 하나다. **원자료는 고치지 않고, 그 시각에 무엇을 보고 판단했는지를 원시 스냅샷과 해시로 함께 남긴다.**

### 10.1 원자료 불변 원칙 (Append-Only)

1. `research/data/*.jsonl`(`research_log`, `openai_gpt54mini_log`, `openai_gpt54mini_nonews_log`,
   `local_llm_log`, `local_llm_nonews_log`)은 **추가 전용**이다. 기존 레코드의 필드 수정·삭제·순서 변경은 하지 않는다.
2. 실행 스크립트는 항상 파일 끝에 1줄을 append 한다(전체 재작성 금지).
3. 오류가 발견되어도 **기존 줄을 고치지 않는다.** 정정 레코드를 새 줄로 추가하고, `research/notes.md`에
   (a) 대상 레코드의 `timestamp_kst`, (b) 오류 내용, (c) 정정 사유, (d) 정정 시각을 적는다.
   정정 레코드에는 `correction_of`(원 레코드의 `timestamp_kst`)를 넣어 연결한다.
   → 본문 표에는 정정 레코드 기준 값을 쓰고, 각주에 정정 이력을 남긴다.
4. 요약(summary) 필드는 원자료에서 언제든 다시 계산할 수 있어야 한다. 요약값과 재계산값이 다르면
   **재계산값을 채택**하고 그 사실을 기록한다(§10.4).

### 10.2 원시 시세 스냅샷 동반 적재

1. 매 정시·마감 실행은 픽을 확정하기 **전에** 그 시각의 원시 시세를
   `research/data/snapshots/YYYY-MM-DD/HHMM_{MARKET}.json` 으로 저장하고, 픽·검증 레코드와 **같은 커밋**에 올린다.
   (파일 배치·스키마 상세는 `research/data/snapshots/README.md`)
2. 스냅샷 필수 키: `snapshot_id`, `captured_at_kst`, `market`, `indices`, `quotes`, `news`,
   `universe_sha256`, `prompt_version`.
   - `quotes`는 그 시점 관측 종목 전체(Track B는 `universe_50.json` 50종목)의 원본 가격·등락률.
   - `news`는 프롬프트에 실제 주입한 헤드라인 원문(없으면 빈 배열).
   - `universe_sha256`은 그 시점 `research/universe_50.json`의 해시다. 유니버스가 몰래 바뀌지 않았음을 보인다.
3. **커밋 시각이 곧 수집 시각의 상한**이다. 따라서 "그 시각 이후 정보를 써서 픽을 만들었다"(look-ahead bias)는
   주장은 Git 타임스탬프와 스냅샷 내용으로 반박된다.
4. 스냅샷도 추가 전용이다. 수집 오류가 있어도 기존 파일을 고치지 않고 새 스냅샷을 추가하며, 사유를 `notes.md`에 남긴다.

### 10.3 SHA-256 매니페스트와 검증 절차

```
python3 research/verify_reproducibility.py                  # 검증 + 요약 출력 (표준 라이브러리만 사용)
python3 research/verify_reproducibility.py --write-manifest # research/data/data_manifest.json 갱신
python3 research/verify_reproducibility.py --strict         # append-only 위반·스냅샷 오류도 실패(exit 1)
python3 research/verify_reproducibility.py --json           # 매니페스트 전체를 JSON으로 출력
```

검사 항목:

| 항목 | 내용 | 실패 시 |
| --- | --- | --- |
| JSON 문법 | 각 JSONL 줄이 유효한 JSON 객체인지(줄 번호·미리보기 기록) | exit 1 |
| 타임스탬프 중복 | `timestamp_kst`(없으면 `source_timestamp_kst`) 중복 0건 | exit 1 |
| 단조 증가 | 위 시각이 기록 순서대로 증가(역행·중복 0건) | exit 1 |
| 타임스탬프 누락 | 모든 레코드에 시각 존재 | exit 1 |
| Append-Only | 이전 매니페스트의 **접두 해시(prefix_sha256)** 와 현재 파일 앞 N건 해시 비교 | `--strict`에서 exit 1 |
| 원시 스냅샷 | `snapshots/**/*.json` 문법·필수 키·파일명 규칙 | `--strict`에서 exit 1 |

`data_manifest.json`에 고정하는 값:

- 파일별 `sha256`(전체), `prefix_sha256`(앞 N건), `last_record_sha256`, `records`, `bytes`
- `first_timestamp_kst` / `last_timestamp_kst`, `monotonic_increasing`
- `append_only.status` — `initial`(최초 기준선) / `unchanged`(변경 없음) / `append_only_ok`(추가만 발생) /
  `rewritten`(과거 레코드 재작성) / `truncated`(건수 감소) / `unknown`
- 스냅샷 파일별 `sha256`·`captured_at_kst`·`quotes` 개수
- `track_recalculation`(§10.4 재계산 결과), `generated_at_kst`, `git_head_at_generation`

운영 규칙:

1. 정시 실행 직후, 주간 성적표 작성 전, 그리고 **논문 투고 직전**에 반드시 `--write-manifest`로 갱신해 커밋한다.
   매니페스트 커밋 해시가 그 시점 데이터 지문이다.
2. `append_only.status`가 `rewritten`/`truncated`이면 그 자체가 이상 신호다. 원인을 확인해 `notes.md`에 적기 전에는
   투고용 수치를 확정하지 않는다.
3. 매니페스트는 `generated_at_kst` 때문에 매 실행마다 바뀐다. 데이터가 그대로면 `unchanged`로 남으므로 정상이다.

### 10.4 단일 진실 기준 성과 재계산 (Summary → Recalculation)

2026-12-01~05 로그의 **레코드별 요약 필드**(`direction_hits`, `net_profit_hits`, `buy_net_hits`,
`fee_cut_accuracy` 등)는 작성 시점마다 표기 관례가 달라 그대로 인용하면 표 간 수치가 어긋난다. 그래서 본문 수치는
**종목 단위 원시 관측에서 다시 계산한 값만** 사용한다.

확인된 차이(2026-12-07 검증): 1시간 검증 블록 30개 중 25개는 요약 필드의 `real_profit_hits`/`net_hit`가
"매수 등락률 `+0.2%` 초과 + 관망 방어 적중"을 **한 숫자로 합친 값(분모 5)** 이었고, 나머지 5개는 0% 기준 등
다른 관례로 계산되어 있었다(예: 2026-12-03 05:00 US `profit_hit` 3/4 vs 재계산 2/4). 어느 쪽이 틀린 것은 아니지만
지표 정의가 다르므로, **요약 필드는 절대 본문 표에 그대로 쓰지 않고** 아래 규칙으로 분리해 보고한다.

재계산 규칙(고정):

| 지표 | 정의 |
| --- | --- |
| 등락률 | 기준가·현재가가 모두 있으면 `(현재가-기준가)/기준가×100`으로 재계산하고, 없을 때만 기록된 등락률을 쓴다 |
| 방향 적중 | `매수(분할)`은 등락률 `> 0`, `관망`은 등락률 `<= 0` (보합은 매수 실패·관망 적중) |
| 실수익 적중 | **매수 종목에 한해** 등락률 `> +0.20%`(왕복 거래비용 차감). 관망은 시장 노출이 0이므로 분모에서 제외 |
| 관망 방어 적중 | 관망 종목 중 등락률 `<= 0`인 비율(하방 방어력) |
| 평균 등락 | 관측 등락률 단순 평균(`avg_return_pct`), 관망을 0.00%로 처리한 포트폴리오 평균(`avg_return_portfolio_pct`)을 함께 보고 |
| 의견 미확인 | 종목 레코드에 의견이 없으면 1시간 전 원본 픽 레코드에서 의견을 조회하고, 그래도 없으면 방향 분모에서 제외 |
| 트랙 구분 | 블록 경로 라벨(`track_a`/`track_b`/`polly_track_ab`) + 티커의 `universe_50.json` 소속 여부로 교차 확인. Arm 1(gpt·로컬) 블록은 Track A·B 집계에서 제외 |

초기 기준선(2026-12-07 09:27 KST 생성 매니페스트, 1h 지평, `research_log.jsonl` 49레코드):

| 구분 | 회차 | 종목 | 방향 적중 | 실수익(+0.2%) | 평균 등락 | 관망 방어 |
| --- | --- | --- | --- | --- | --- | --- |
| Track A (전체 시장) | 12 | 60 | 23/60 (38.3%) | 10/46 (21.7%) | −0.43% | 10/14 (71.4%) |
| Track B (유니버스50) | 5 | 25 | 7/25 (28.0%) | 4/20 (20.0%) | −0.16% | 2/5 (40.0%) |
| A/B 공통 (Polly 픽) | 13 | 65 | 30/65 (46.2%) | 17/45 (37.8%) | +0.12% | 7/20 (35.0%) |

- **Track B 라벨 단독 검증은 2026-12-02 16:00 KST까지다.** 이후 회차는 `universe_50_picks_matches_track_a`(7건)로
  Track A와 픽이 동일해 A/B 공통으로 집계된다. 따라서 Track B 성과는 티커가 `universe_50.json`에 속하는지로
  다시 나눈 교차 검증으로 이어서 산출한다(유니버스 소속 96종목: 방향 36/96=37.5%, 실수익 19/73=26.0%, 평균 −0.28%).
- 위 수치는 표본이 5거래일 미만인 초기값이다. 본문 1차 평가는 §3의 1거래일·3거래일 종가 지평으로 하고,
  1시간 지평은 신호 반응성(secondary) 지표로만 쓴다.

### 10.5 한계와 보완 (심사 대응)

1. **Git 이력은 저장소 관리자가 재작성(force push)할 수 있다.** 매니페스트 커밋 해시를 GitHub Actions 실행 기록
   (URL·run id), ORCID/arXiv 사전 등록, 외부 타임스탬프 서비스 등 **저장소 밖 고정점**과 교차로 남겨 보완한다.
2. 검증기는 "검증 시점 이후"의 변조를 잡는다. 매니페스트 **최초 기준선(2026-12-07) 이전** 구간은 `initial`로만
   남으므로, 최초 기준선 커밋 해시와 그 시점 `sha256`을 논문 부록(Data Availability Statement)에 명시한다.
3. 데이터 생성자가 1인이라 독립 복제 실험이 아니다. 대신 ① 프롬프트·입력 전문 저장, ② 결정론 파라미터
   (`temperature=0`, `seed`), ③ 원시 스냅샷 재주입(`--replay`, Arm 1-L)으로 "제3자가 같은 입력으로 재현 가능"을 보인다(§4.1~4.2).
4. 스냅샷은 저장소 용량을 늘린다. 50종목·일 8회 기준 월 수 MB 수준이며, 원자료 보존을 위해 분할·압축·삭제하지 않는다.

## 11. V2 입력 조건 변경 — 장중 외국인·기관 수급 가집계 (2026-12-12 추가, 12/14~)

### 11.1 무엇이 바뀌었나

| 구분 | V1 (2026-12-01 ~ 12-12) | V2 (2026-12-14 ~) |
| --- | --- | --- |
| Arm 0 퀀트 수급 입력 | 확정치(`FHKST01010900`)만 — 정규장 중엔 당일 행이 비어 `is_stale`(당일 수급 성분 중립 0) | 확정치 + **장중 추정가집계**(`HHPTJ04160200`, 실계좌) |
| Arm 0 수급 비중 | 15% (기술지표 85%) | **25%** (기술지표 75%, 기존 상대비율대로 비례 축소) |
| Arm 1·1-L 입력 스냅샷 | 시세 + 지수 + 뉴스 헤드라인 | 시세 + 지수 + 뉴스 헤드라인 + **50종목 장중 수급 가집계** |
| 프롬프트 템플릿 | — | `v2.1-provisional-supply` (규칙 스냅샷 `v2-alpha-filter.md` **동결 유지**) |
| 로그 태그 | — | `experiment_phase`, `supply_data_included`, `supply_coverage`, `supply_slot`, `supply` |

- Arm 1-L(로컬 LLM)은 Arm 1이 **실제 전송한 프롬프트를 바이트 그대로 재주입**하므로, 별도 코드 없이 같은 가집계 입력을 받는다
  (`supply_data_included`·`experiment_phase`를 출처 레코드에서 복사해 로그에 남긴다).
- `--no-news`(순수 수치 조건) arm에도 가집계는 **수치 데이터**이므로 포함한다. 가집계까지 제외한 조건은 `--no-supply`로만 만든다.

### 11.2 왜 바꿨나 (공정성)

V1에서 Arm 0은 장중 수급이 없어 "약한 베이스라인"이었다. 이 상태로 LLM과 비교하면 심사에서
"비교군이 자기 성능을 못 낸 조건이었다"는 지적을 받는다. 그래서 **동일 시점·동일 유니버스·동일 정보**로
양쪽에 장중 수급을 넣어 입력 패리티를 맞췄다(사용자 결정, 안 B).

### 11.3 가집계의 성격과 신선도 가드 (반드시 함께 보고)

- 가집계는 증권사 직원이 장중에 집계·입력한 **잠정치**다(외국인 09:30/11:20/13:20/14:30, 기관 10:00/11:20/13:20/14:30,
  ±10분 변동). 확정치가 아니므로 Slack·프롬프트·본문 어디서든 `가집계`로 표기한다.
- **2026-12-12 실측(휴장일)**: TR은 직전 거래일 입력 5구간을 그대로 반환했다. 따라서 ① 조회는 평일 **09:40~15:31**로 제한하고
  (첫 입력 +10분 여유), ② 지금 시각에 존재할 수 없는 입력구간(예: 09:45인데 14:30)이 오면 **직전 거래일 값으로 보고 버린다**
  (`stock-monitor`: `_expected_provisional_slot`, `stock_analyzer`: `supply_kis.expected_slot`, +1구간 허용).
  이 두 장치로 전일 가집계가 당일 수급으로 둔갑하는 것을 막는다.

### 11.4 V1/V2 비교 시 주의 (교란 요인)

V1→V2에서 **입력(가집계 유무)** 과 **수급 비중(15%→25%)** 이 함께 바뀌었다. 따라서
- V1 vs V2의 성과 차이는 "가집계 효과 + 비중 효과"의 합으로만 해석하고, 둘을 분리하려면
  V2 구간에서 `--no-supply`(가집계 제외) ablation 또는 비중 고정 ablation을 **별도 구간**으로 돌린다.
- Track B(고정 50종목)에서 Arm 0 / Arm 1 / Arm 1-L 세 주체는 **같은 날 같은 시각의 같은 가집계**를 입력으로 받는다
  (`supply_slot`·`supply_coverage`가 로그에 남으므로 회차별로 대조 가능).

## 12. V1 → V2 장중 가집계 수급 전후 비교 (2026-12-16 추가)

### 12.1 목적·지위
V2(2026-12-14~)에서 새로 입력된 장중 외국인·기관 추정가집계(§11)가 선택 적중률에 어떤 차이를 동반했는지
V1 기간의 관측과 비교한다. 이 비교는 **전후 기술통계(pre-post descriptive)**로만 보고하며 인과효과 주장은 하지 않는다.

### 12.2 창과 표본
- V1 기준선: 2026-12-07 ~ 2026-12-11 (5거래일, 가집계 없음).
- V2 처치 후: 2026-12-14 ~ (국내 거래일, 당일 기준 마지막 KR 거래일까지 연장).
- 분석 단위: 국내 정규장 라운드(권고 09:00~15:00, 하루 7라운드 × 5종목)의 1시간 뒤 검증.
- **수급 유효(elegible) 표본**: 10:00~15:00 라운드(하루 6라운드)만. 09:00 라운드는 가집계 첫 입력(09:30 ±10분)
  이전이라 `supply_coverage=0`(모든 arm 동일)이므로 수급 비교에서 제외하고 '수급 비대상'으로 따로 표기한다.
  16:00 마감 라운드는 1시간 검증 대상이 아니고, 미국장은 수급 데이터 대상이 아니다.
- 2026-12-16 기준: V2 2거래일(12/14~15), 유효 60종목/arm. 10거래일 미만은 예비(preliminary)로만 인용한다.

### 12.3 지표
- 방향 적중(매수(분할) > 0, 관망 ≤ 0), 실수익/방어 적중(매수 > +0.2%, 관망 ≤ 0).
- 같은 정의로 V1·V2를 각각 집계하고 Δ%p를 낸다. 표본(n)·라운드 수를 함께 적는다.
- 같은 시각 라운드끼리의 paired 비교(표본 확충 후 Wilcoxon signed-rank 또는 permutation test).

### 12.4 함께 보고할 교란
- V1→V2에서 입력(가집계)과 Arm 0 수급 비중(15%→25%)이 함께 바뀌었다(§11.4). 차이는 두 효과의 합으로만 해석한다.
- 시장 국면이 다르다: W50에는 12/11 `-5.36%` 급락일이 있었고, V2 예비기간은 12/14 `-1.32%`·12/15 `-2.36%` 하락일이었다.
- V2 조건(프롬프트·수급 주입)의 동결은 2026-12-16 현재 사용자 확정 전이다.

### 12.5 재현·갱신
- `python3 research/supply_effect_analysis.py` — research_log(폴리 Track A/B 기록 검증 블록), gpt·로컬 로그를 읽어
  V1/V2 표를 계산한다(표준 라이브러리만).
- 예비 결과표: `research/supply_v1_v2_preliminary.md`. 데이터가 늘면 같은 스크립트로 갱신한다(2026-12-28 09:00 1차 갱신 예약).
