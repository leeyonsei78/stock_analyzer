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
- 실행: 집 PC에서 매일 저녁 1회 배치 `python research/run_local_replay.py --git-push`.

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

### 5.2 실험 변인 및 차이점 (Independent Treatment Variables)
각 Arm이 창출하는 알파의 원인을 분리 규명하기 위해 다음 두 축으로 차이점을 명시한다:

| 구분 | Arm 0 (Quant Baseline) | Arm 1 (Fixed LLM API) | Arm 2 (Autonomous Agent) |
| --- | --- | --- | --- |
| **모델 / 주체** | 결정론적 룰 알고리즘 (`stock-monitor`) | `gpt-5.4-mini` (단일 모델 동결) | 상용 자율 에이전트 (폴리) |
| **추론 구조** | 점수 산식 기반 정적 필터링 | 단일 API 호출 1회 (Single-pass, no tools, temp=0.0) | 다단계 자율 탐색·교차 검증 루프 (Agentic loop) |
| **입력 정보 모달리티** | 정형 수치 (수급 30% + 지표 70%) | 정형 수치 스냅샷 + 정적 RSS 헤드라인 | 정형 수치 + **장중 실시간 웹 검색 (동적 뉴스·외신·공시·수급 맥락)** |
| **탐색 유니버스** | 고정 50종목 / 동적 스캔 | **고정 50종목 (Track B 전용)** | **고정 50종목 (Track B) + 전체 시장 (Track A)** |

---

## 6. Reviewer Defense & Modular Ablation Strategy (심사위원 지적 대응 및 모듈화 설계)

실시간 뉴스 및 웹 검색 맥락의 도입은 논문의 핵심 차별점이지만, 엄격한 심사위원(Reviewer)이 "외부 웹 검색의 비결정론적 가변성(Uncontrolled external web variance)"이나 "정량 퀀트 대비 입력 데이터 불균형"을 지적할 가능성이 있다. 이를 위해 **모듈형 2단계 논문 구조(Modular Two-Tier Structure)**로 설계한다.

```
[ Tier 1: Core Controlled Experiment (본문 메인) ]
  - 비교 대상: Arm 0 (Quant Baseline) vs Arm 1 (Fixed LLM API, gpt-5.4-mini)
  - 조건: 완전 통제된 동일 정형 데이터 + 정적 스냅샷 헤드라인 + 동결 파라미터 (100% 재현 가능)
  - 방어력: 입력 대칭성과 결정론적 파라미터가 보장되므로 공정성·재현성 시비가 원천 차단됨.

[ Tier 2: Modular Ablation Study (독립 분석 절 또는 케이스 스터디) ]
  - 제목 예시: "Ablation Analysis: The Marginal Alpha of Real-Time News via Autonomous Agentic Search"
  - 분석 내용: 정량 수치만 본 Arm 1 대비, 실시간 뉴스와 시황 맥락을 동적으로 반영한 Arm 2의 성과 차이 비교.
    (예: 젠슨 황 청문회 칩 유출 뉴스, CATL 급락 등 장중 돌발 뉴스 발생 시 리스크 방어 및 섹터 순환매 탐지 능력)
  - 전략적 이점:
    1) 심사위원이 수용할 경우: "단순 고정 LLM을 넘어 실시간 정성 뉴스를 해석하는 에이전트 시스템의 초과수익 및 리스크 헤지 기여도"를 입증하는 논문의 가장 강력한 셀링 포인트가 됨.
    2) 심사위원이 공정성/재현성 문제를 제기할 경우: 메인 결과(Tier 1)의 결론은 100% 유지한 채, Tier 2 섹션만 별도 토론(Discussion)이나 부록(Appendix)으로 넘기거나 깔끔하게 제외할 수 있어 논문 본체 심사에 전혀 악영향을 주지 않음.
```

