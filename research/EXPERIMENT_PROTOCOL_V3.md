# Live Forward Experiment Protocol — V3 (Pre-registration, 2027-01-04 ~)

- **문서 버전**: V3 (2026-12-19 확정) — 이전 `EXPERIMENT_PROTOCOL.md`(V1/V2, 2026-12-01~12-19)의 후속
- **2026년 12월(V1/V2)**: **파일럿·개발 검증 구간**으로 분리 보관 (확증 분석 표본에서 제외, 부록/방법론 근거로만 사용)
- **V3 본 실험 개시**: **2027년 첫 거래일 2027-01-04(월) 09:00 KST**
- **V3 본 실험 기간**: **60거래일** (2027-01-04 ~ 2027-03-30 전후, 국내 공휴일 확정 후 고정) — 매일 7라운드(09:00~15:00), arm당 약 420라운드 · 2,100픽
- **동결 규칙**: 프롬프트 `v2-alpha-filter` · 파라미터(`gpt-5.4-mini`, `temperature=0.0`, `seed=42`) · Arm 0 가중치(수급 25% + 기술 75%, V2 조건) — 60거래일 동안 변경 금지
- **개정 원칙**: 규칙을 자주 바꾸지 않는다. **60거래일+의 장기·일관된 데이터 축적을 최우선**으로 하고, 적중률 개선에 쓸 변수(확신도·수급·거래량·국면 지표·EW-50 등)는 규칙을 흔들지 않는 선에서 **원자료 필드로 빠짐없이 기록**해 사후 다각도 분석에 쓴다.
- **동반 스크립트**: `slot_utils.py` · `ew_benchmark.py` · `snapshot_writer.py` · `eval_common.py` · `verify_reproducibility.py`
- **진단 문서**: `work/stock_paper_q1/data_logic_gap_diagnosis.md` (§9 V3 반영 addendum)

---

## 0. 한눈 요약 — 2026년 12월(파일럿)에서 V3로 바뀌는 것

| 항목 | 2026년 12월 파일럿 (V1/V2) | V3 (2027-01-04 ~) |
| --- | --- | --- |
| 지위 | 파일럿·개발 검증 (표본 14거래일) | **본 논문용 확증 표본 (60거래일)** |
| 슬롯 매칭 | 사후에 "그 시간대 가장 이른 실행" 규칙 | 모든 로그에 `slot_id`(예 `2027-01-04T09:00+09:00`) 명시, `slot_status`(canonical/ad_hoc) |
| 1h 결과(15:00 슬롯) | 다음 실행(16:00)의 NXT 시세 | **당일 공식 종가(15:30)** — `target_source="official_close"` |
| 16:00 마감 스냅샷 | NXT 시세를 `quotes`에 그대로 저장 | `official_close`(KRX 공식 종가)와 `nxt_price` **분리 필드**, `price_basis="official_close"`, 16:00 라운드는 패널 제외 |
| 벤치마크 | 지수(KOSPI/KOSDAQ)만 | **지수 + EW-50**(고정 50종목 동일가중 `ew50_return`/`ew50_level`) 상시 |
| 규칙 위반 | gpt·로컬만 기록(폴리는 없음) | 전 arm 공통 `rule_violation_summary`(+4% 추격매수) · `compliance_rate` |
| 관망 회계 | 방향 지표와 포트폴리오 해석 혼재 | `hold_accounting`: 방향(매수>0·관망≤0) / 실수익(매수만 >+0.20%) / 포트폴리오(관망 0.00%·매수 −0.20%) / `cash_weight_pct` 별도 |
| 형식 실패 | arm마다 표기 혼재 | `format_status` ∈ {ok, invalid, parse_error, error, missing} 로 표준화 |
| 스냅샷 검증 | 19개 중 14개 FAIL인데 `overall_ok=True` | 스키마·레코드 미준수 시 **overall_ok=False**; `legacy_v1`(2026-12)은 분류만 하고 실패로 세지 않음 |
| 지평 | 1h 중심(1d~5d 표본 부족, 20d 0건) | **1·3·5·10·20거래일 스윙 중심** + 1h는 보조(신호 반응성) |
| 실험군 | Baseline 하나 | **V3-Baseline(논문 비교, 규칙 동결)** / **V3-Alpha(적중률·사업화 개선 트랙)** 분리 |

---

## 1. 연구 질문과 가설 (V3)

V3-Baseline(§4)은 2026년 12월 파일럿과 같은 비교 질문을 60거래일 표본으로 확증한다.

- **H1 (LLM > 결정론적 퀀트)**: 동일 유니버스(고정 50종목)·동일 정시 라운드에서 LLM 선택(Arm 1, Arm 1-NoNews)이 Arm 0(퀀트)보다 비용(왕복 0.20%) 차감 후 순알파·적중률이 높은가. — 파일럿에서 Arm 0의 픽 단위 원장이 없어 검정 불가였던 가설. V3부터 Arm 0 원장을 매 라운드 축적한다(§7).
- **H2 (모델 교체: API vs 로컬 open-weight)**: 같은 프롬프트를 바이트 단위로 재주입한 Arm 1-L(14B)이 Arm 1(gpt-5.4-mini)과 성과·규칙 준수에서 어떻게 다른가.
- **H3 (뉴스 알파)**: 정적 헤드라인 텍스트(뉴스 포함 vs `--no-news`)가 선택을 바꾸고 성과를 개선하는가.
- **H4 (자율 에이전트)**: 자율 웹 탐색 에이전트(Arm 2)가 고정 API 호출(Arm 1)보다 나은가.
- **H5 (장중 가집계 수급)**: 장중 외인·기관 추정가집계(V2 입력)가 선택에 기여하는가 — V3에서는 조건이 고정된 상태의 전향 관측으로만 다룬다.
- **H6 (지평 의존성 — V3 신설)**: 알파·적중률이 지평(1h·1d·3d·5d·10d·20d)에 따라 어떻게 감쇠/증가하는가. 1h의 거래비용 장벽을 넘어 **1·3·5거래일 스윙 지평**에서 신호가 살아 있는가.
- **H7 (선별·국면 조건 — V3 신설, V3-Alpha 전용)**: 고확신(confidence)·외인/기관 동반 수급·거래량 결합 필터, 시장 국면 게이트가 적중률을 높이는가 (§6, §8).

---

## 2. V3 설계 원칙 — 데이터 축적 최우선

1. **표본이 먼저다.** 2026년 12월 파일럿의 최대 한계는 표본(14거래일·76~89 페어드 라운드·20d 0건)과 독립성(라운드 내 ICC 0.35~0.46, 설계효과 2.4~2.9)이었다. V3는 60거래일 동안 **규칙·프롬프트·파라미터를 바꾸지 않고** 같은 조건의 데이터를 쌓는 데 집중한다. 심사·사업화 질문은 쌓인 데이터로 **사후 다각도 분석**으로 답한다.
2. **규칙 변경 금지, 필드만 확장.** 적중률 개선 후보(확신도, 수급, 거래량, 국면 지표, EW-50 등)는 픽을 바꾸는 규칙이 아니라 **매 레코드에 원자료 필드로 빠짐없이 기록**한다. 어떤 분석도 기록된 원자료에서 다시 유도할 수 있어야 한다.
3. **V3-Baseline 과 V3-Alpha 분리.** 논문 비교용 Baseline(§4)과 적중률 개선·사업화 트랙 Alpha(§6)는 arm ID·로그·`protocol_track` 필드로 구분하고 **절대 한 표에 합산하지 않는다**. Baseline 데이터로 Alpha 규칙을 튜닝하지 않는다(같은 표본에서 발견한 규칙은 사후 탐색적 분석으로만 표기).
4. **원자료 불변(Append-Only).** 기존 줄을 고치지 않는다. 오류는 정정 레코드 추가 + `notes.md` 기록(프로토콜 V1 §10.1 승계).
5. **자동 구속 게이트.** `verify_reproducibility.py`가 스냅샷 V3 스키마와 V3 레코드(`slot_id`·EW-50)를 검증하고, 미준수는 `overall_ok=False`로 드러낸다.

---

## 3. 일정·거래일 달력 (60거래일)

| 구간 | 거래일 | 날짜(추정) | 상태 |
| --- | --- | --- | --- |
| 파일럿 V1/V2 | 14 | 2026-12-01 ~ 2026-12-18 (+12-19 US) | 보관·부록 전용 (확증 표본 제외) |
| V3 본 실험 1일차 | 1 | **2027-01-04(월)** | V3 개시 |
| 20일 지평 첫 성숙 | 20 | 2027-01-29 전후 | 1월 4일 라운드의 20d 결과 성숙 |
| 1차 중간 점검(탐색적) | 30 | 2027-02-15 전후 | 기술통계·20d 첫 10거래일 코호트만 |
| 2차 최종(확증 분석) | 60 | **2027-03-30 전후** | 전 지평(1h~20d) 확증 분석 |

- 거래일 달력은 2027년 국내 공휴일(신정 1/1, 설날 2/6~8 대체 포함, 삼일절 3/1 등) 확정 후 고정한다. 위 날짜는 추정이며 달력 확정 시 이 표만 갱신한다(규칙 변경 아님).
- 60거래일 = 7라운드/일 × 60 = **arm당 420라운드 · 2,100픽**(09:00~15:00 KST). 16:00 마감 라운드는 패널 제외(§5.3).
- 결측이 생기면 지우지 않는다: `slot_outcome` ∈ {ok, schedule_miss, format_fail, market_closed, ad_hoc_excluded}로 라벨하고 ITT(전체)와 per-protocol(ok만) 두 수치를 병기한다.

---

## 4. V3-Baseline 실험군 (논문 비교용 — 규칙 동결)

| Arm | 주체 | 입력 | 상태 |
| --- | --- | --- | --- |
| **Arm 0** | 결정론적 퀀트 `stock-monitor` (투자자 수급 25% + 기술지표 75%, V2 조건 동결) | 수치(시세·거래량·기술·수급 가집계) | **V3부터 픽 단위 원장 축적**(§7) |
| **Arm 1** | `gpt-5.4-mini`, 단일 API 호출 1회, `temperature=0.0`, `seed=42`, `json_object` | 스냅샷 50종목 + 지수 + 뉴스 헤드라인 + 장중 가집계 | 동결 (변경 없음) |
| **Arm 1-NoNews** | Arm 1과 동일, 뉴스 블록만 제거 (`--no-news`) | 수치 + 가집계 | 동결 |
| **Arm 1-L** | 로컬 `qwen2.5:14b` — Arm 1이 실제 전송한 프롬프트 **바이트 동일** 재주입, `json_schema` 뼈대 강제 | Arm 1과 동일 | 동결 |
| **Arm 1-L-NoNews** | Arm 1-NoNews 프롬프트 재주입 | 동일 | 동결 |
| **Arm 2** | 자율 에이전트(폴리) — Track A(전체 시장) + Track B(고정 50종목) | 실시간 웹 검색 + 시세 | 동결 |

- 공통 규칙 프롬프트: `prompts/v2-alpha-filter.md` (동결). 5종목, `매수(분할)`/`관망`, **당일 +4% 이상 추격매수 금지**(위반해도 픽은 버리지 않고 `rule_violations`에 기록).
- 다섯 arm 모두 같은 정시(09:00~15:00 KST)·같은 유니버스(`universe_50.json`)·같은 1·3·5·10·20거래일 종가 채점을 쓴다.
- **`protocol_track: "V3-Baseline"`** 이 레코드 최상위에 들어간다(`base_record`·로컬 레코드).

---

## 5. 공통 스키마 — 슬롯 · 가격 · 벤치마크

### 5.1 슬롯 ID (`slot_utils.py`)

| 필드 | 정의 |
| --- | --- |
| `slot_id` | 실행 시각(KST)을 그 시각이 속한 **정시 00분**으로 내림한 ISO-8601. 예 `2027-01-04T09:00+09:00` |
| `slot_minute_offset` | 실행 시각 − 슬롯 시작(분), 0~59 |
| `slot_status` | `canonical`(오프셋 ≤ 10분) / `ad_hoc`(> 10분) |
| `slot_type` | KR: 09~15시 `regular`, 16시 `close`, 08시 `premarket`, 그 외 `off_hours`. US: 06시 `close`, 22~05시 `regular` |
| `ad_hoc` | `slot_status == "ad_hoc"` 의 불리언 |

- **분석은 `slot_id` 로만 매칭**한다. 같은 `slot_id` 에 실행이 여러 번(지터·재시도) 있으면 `slot_status=canonical` 중 최초다운 실행을 쓰고, `ad_hoc` 실행은 버리지 않고 별도 표기(`ad_hoc=true`)한다.
- 모든 로그(openai·local·research_log)에 공통 필드로 들어간다: `run_openai_experiment.py`(base_record), `run_local_replay.py`(source slot 상속), 폴리 `research_log.jsonl`(작업 규칙 `action.md` §7).

### 5.2 지평별 진입가·목표가 (시점 통일)

| 지평 | 목표 | `target_source` | 비고 |
| --- | --- | --- | --- |
| 진입가(entry) | 추천 시점 시세(`price_at_recommendation`) | `quotes_at_recommendation` | 정규장 체결가(정시 스냅샷) |
| **1h** | 다음 정시 슬롯의 시세(10:00→…→15:00). **15:00 슬롯은 당일 공식 종가(15:30)** | `next_slot_quote` / `official_close` | 15:00 라운드는 "종가 기준 30분" 라벨 |
| **1d·3d·5d·10d·20d** | N거래일 뒤 **공식 종가**(KRX 정규장 종가) | `official_close` | 16:00 NXT 시세는 채점에 쓰지 않는다 |
| 16:00 라운드 | — | — | **패널 제외**(`slot_type=close`). 공식 종가 확인·스냅샷 검증용으로만 기록 |

### 5.3 공식 종가 vs NXT 분리 — 스냅샷 V3 (`snapshot_writer.py`)

- 16:00 KR_CLOSE 스냅샷은 `official_close`(KRX 정규장 공식 종가)와 `nxt`(NXT 시간외 시세)를 **별도 필드**로 저장하고, 각 `quotes[t]` 에 `official_close`·`nxt_price` 키를 둔다. `quotes[t].price` 는 **채점 기준가 = 공식 종가**, `price_basis="official_close"` 다. NXT 를 기준가로 쓰지 않는다(파일럿에서 최대 3.37% 왜곡).
- V3 스냅샷 필수 키: `schema_version="v3"`, `snapshot_id`, `captured_at_kst`, `slot_id`, `slot_status`, `market`, `session`, `price_basis`, `source`, `indices`, `quotes`, `news`, `universe_sha256`, `prompt_version`, `benchmark{ew50_return, ew50_level, ew50_n, kospi_change_pct, …}`. KR_CLOSE 는 추가로 `official_close{}`, `nxt{}`.
- 스냅샷 생성은 반드시 `python3 research/snapshot_writer.py --market KR_CLOSE --input <json> --out research/data/snapshots/YYYY-MM-DD/1600_KR_CLOSE.json` 으로 한다(검증 실패 시 생성 거부).
- **2026년 12월 스냅샷 19개는 `legacy_v1`**으로 자동 분류해 보존한다(고치지 않음). 2027-01-04 이후 파일은 `schema_version="v3"` 가 아니면 검증 오류다.

### 5.4 벤치마크 — 지수 + EW-50 (`ew_benchmark.py`)

| 필드 | 정의 |
| --- | --- |
| `ew50_return` | 유니버스 50종목 당일 등락률(`change_pct`)의 **단순 평균** = 직전 거래일 공식 종가 대비 동일가중 수익률(%) |
| `ew50_level` | 직전 종가를 1000으로 둔 의사지수 = 1000×(1+`ew50_return`/100). 같은 날 두 시점의 구간 수익률 = (level₂/level₁ − 1)×100 |
| `ew50_n` / `ew50_missing` | 계산에 쓴 종목 수 / 빠진 종목(조용히 채우지 않음) |
| `kospi_level`·`kospi_change_pct` / `kosdaq_*` | 같은 시점 지수 레벨·등락률 |

- **선택 알파(selection alpha) = arm 포트폴리오 수익률 − EW-50 구간 수익률**. 시장 알파 = arm − KOSPI(같은 구간).
- 매 실행 레코드·스냅샷에 `benchmark{…}` 와 최상위 `ew50_return`, `ew50_level`, `kospi_change_pct`, `kosdaq_change_pct` 를 함께 저장한다. `verify_reproducibility.py` 의 `v3_record_conformance` 가 V3 레코드의 `slot_id`·`ew50_return` 누락을 검사한다.

### 5.5 레짐·확신도 원자료 필드 (규칙에 쓰지 않음 — 사후 분석용)

레코드 `regime{…}` 블록(모든 arm): `n_quotes`, `breadth_up_pct`(상승 종목 비율), `breadth_mean_change_pct`, `volume_sum`, `supply_coverage`, `foreign_net_sum`, `institution_net_sum`, `supply_both_buy_count`(외인·기관 동시 순매수), `mean_confidence`, `n_confidence_ge_0_5`, `n_confidence_ge_0_6`.

그 밖에 이미 기록되는 원자료: `picks_snapshot[].confidence`, `price_at_recommendation`, `day_change_pct_at_recommendation`; `quotes[t].volume`·`open/high/low/close`·`change_pct`; `supply[t]{foreign, institution, sum}`(가집계 잠정치) · `supply_data{coverage, slot}`; `indices`(KOSPI·KOSDAQ 레벨·등락률, 기간별 고가·저가).
사후 파생(기록된 원자료·공개 일봉으로 계산): 지수 5/20/60일 이평선 위치, VKOSPI/VIX 수준, 외국인 연속 순매도 일수, 거래량비(volume / 20일 평균), 종목별 변동성(ATR%).

---

## 6. V3-Alpha 트랙 (적중률 개선·사업화) — Baseline 과 분리

> **원칙**: V3-Alpha 는 ① Baseline 데이터로 사후 분석(분석 전용) 먼저, ② 실거래·사업화 규칙으로 쓰기 전에 별도 arm 으로 사전 등록·전향 검증. 어느 단계에서도 V3-Baseline 표·규칙에 섞지 않는다. 레코드에 `protocol_track: "V3-Alpha"`, 별도 arm ID(`V3A-…`)·별도 로그 파일을 쓴다.

### 6.1 (a) 예측 지평 전환 — 1h 단타 → 1·3·5거래일 스윙 중심

- 파일럿 사실: 1h 순포트폴리오는 전 arm −0.19~−0.34%/라운드, 왕복 0.20% 비용이 신호 크기보다 컸다. 1h는 학술적 **신호 반응성 프로브**로만 두고, 사업·논문의 주 지평은 **1·3·5거래일(스윙)**으로 옮긴다.
- 스윙 전환의 이점: 회전율↓ → 거래비용 1회(0.20%)가 3~5일 수익에만 붙는다. 10d·20d로 신호 감쇠 곡선(decay curve)을 그려 최적 보유 지평을 찾는다.
- V3 데이터 설계: 모든 픽에 1h·1d·3d·5d·10d·20d 결과를 매일 성숙 시점에 채운다(§9). 사업화 가설: "1·3·5일 스윙에서 비용 차감 후 선택 알파 > 0".

### 6.2 (b) 고확신(High-Confidence) + 외인/기관 동반 수급 + 거래량 결합 필터

- 무조건 5종목 매수를 고집하지 않고 **선별 진입 · 관망(현금) 비율 확대**를 후보로 둔다(cash weight 는 `hold_accounting.cash_weight_pct` 로 항상 별도 보고).
- 후보 결합 신호(전부 이미 기록되는 원자료 필드):
  - `confidence ≥ 0.6` (Arm 1/1-L 응답의 확신도, 0~1)
  - 외인·기관 **동반 순매수**: 가집계(V2) `foreign > 0 and institution > 0`(또는 `supply_both_buy_count` 상위), 확정치 교차 확인
  - 거래량: `volume_ratio ≥ 1.2`(당일 거래량 / 20일 평균) 또는 거래대금 상위
- 판정은 사후 분석으로: `confidence` 구간별·수급 동반 여부별·거래량비 구간별 적중률/순알파. Baseline 픽을 그대로 두고 **필터만 씌운 부분집합**을 비교한다(규칙 무변경).

### 6.3 (c) 시장 국면(Regime) 게이트

- 국면 정의(사후 파생, 기준은 사전 고정):
  - 추세: KOSPI 종가 vs 20일·60일 이평선(위: 공격 / 아래: 방어)
  - 변동성: VKOSPI(또는 VIX) ≥ 25 → 위험 회피
  - 수급: 외국인 연속 순매도 ≥ 3거래일 → 방어
- 게이트 규칙(후보): 방어 국면이면 신규 매수 비중 축소·관망/현금 비중 상향(예: 현금 ≥ 60%), 공격 국면이면 정상 5픽. 국면별 층화 성과(상승/하락/패닉)를 함께 보고한다.
- V3 원자료: `benchmark`(지수 레벨) · `regime`(시장 폭·수급 합계) · `supply`(종목별)로 국면 지표를 사후 계산할 수 있다.

### 6.4 (d) Baseline 과 Alpha 의 분리 운영

| 구분 | V3-Baseline | V3-Alpha |
| --- | --- | --- |
| 목적 | 논문 확증 비교(H1~H6) | 적중률·알파 개선, 사업화(H7) |
| 규칙 | `v2-alpha-filter` 동결, 5픽, 09~15시 | 별도 arm ID (`V3A-HC`, `V3A-RegimeGate`, `V3A-Swing` 등), 사전 등록 |
| 로그 | 기존 로그 파일 | 별도 로그(또는 `protocol_track="V3-Alpha"` 구분) |
| 표 | 논문 본문 표 | 부록·별도 절 — **합산 금지** |
| 튜닝 | 60거래일 동안 금지 | Alpha 규칙은 Baseline 표본으로 발견 시 "탐색적" 표기, 전향 검증 별도 |

---

## 7. Arm 0(결정론적 퀀트) 픽 단위 원장 — V3부터 축적

- 파일럿에서는 Arm 0의 주간 집계만 있어 H1(LLM vs 퀀트)이 성립하지 않았다.
- V3부터 `stock-monitor`가 매 정시 실행마다 **유니버스 50종목 전 종목의 신호**를 원장으로 남긴다:
  - `data/arm0_ledger/signals.jsonl` — 슬롯×티커별 `signal`(강한 매수/매수/관심/보유/매도/강한 매도), `score`, `price`, `expected_return_pct`, `day_change_pct`, `rsi`, `volume_ratio`, `foreign_net`, `institution_net`, `ma5/20/60`, `universe_rank`, `is_top5`, `pick_action`(`매수(분할)`/`관망`), `slot_id`, `slot_status`, `supply_source`, `experiment_phase`.
  - `data/arm0_ledger/evaluations.jsonl` — (slot×ticker×horizon) 1h·1d·3d·5d·10d·20d `target_price`·`target_source`·`return_pct`·`hit`.
  - `data/arm0_ledger/arm0_picks_ledger.csv` — 슬롯별 **Arm 0 상위 5종목 픽**(score 순위 1~5) + 지평별 수익률 평탄화 뷰(논문 패널과 1:1 조인용).
- Arm 0 의 Track B 5픽 규칙(사전 고정): 유니버스 50종목을 `score` 내림차순 정렬해 상위 5종목. 신호가 `매수`/`강한 매수`면 `매수(분할)`, 그 외(`관심`·`보유`·`매도`·`강한 매도`)는 `관망`(현금). 다른 규칙(예: 매수 신호만, score≥θ)은 원장의 원자료로 사후 파생한다.

---

## 8. 공통 평가·회계 표준 (`eval_common.py`)

1. **규칙 위반(+4% 추격매수) — 전 arm 공통**: `rule_violation_summary(picks, quotes)` → `n_picks, n_buy, n_violations, violation_rate_pct(= 위반/매수), compliance_rate_pct, violations[]`. 위반 픽은 버리지 않는다.
2. **관망 회계 — `hold_accounting(outcomes, cost_pct=0.20)`**:
   - 방향 적중: 매수 `> 0`, 관망 `≤ 0` (보합은 관망 적중·매수 실패)
   - 실수익 적중: **매수만** `> +0.20%`(관망은 분모 제외)
   - 관망 방어 적중: 관망 중 `≤ 0`
   - 포트폴리오: 관망 `0.00%`(현금), 매수 `(등락률 − 0.20%)`, 동일가중; **`cash_weight_pct` 별도 보고**
3. **형식 실패 표준화 — `format_status(record)`**: `ok` / `invalid`(검증 실패, gpt의 `error+stage=validate` 포함) / `parse_error` / `error`(API·수집 전송 오류) / `missing`. 형식 실패율 `format_failure_rate_pct` 는 선택 성과와 분리 보고.
4. **지평별 수익률**: 1h·1d·3d·5d·10d·20d. 지수 알파 = 같은 구간 KOSPI 등락률 대비, 선택 알파 = 같은 구간 EW-50(`ew50_return_between` 또는 두 스냅샷 level 비) 대비.
5. **거래비용 시나리오**: 0.10 / 0.20 / 0.30% 병기(본문 주 수치는 0.20%).
6. **집계 단위**: 라운드(클러스터)가 추론 단위. 5픽은 독립 관측이 아니다(ICC·설계효과·실질 표본 보고). h ≥ 3d는 일(day) 단위 클러스터/블록 부트스트랩.
7. **다중비교**: 1차 확증 대비는 소수 사전 지정(예: Arm 1 vs Arm 1-NoNews 1d 순알파, Arm 1 vs Arm 2 3d 순알파, Arm 1 vs Arm 0 1d 순알파) + Benjamini–Hochberg FDR. 그 외는 탐색적.

---

## 9. 장기(60거래일+) 데이터 수집·검증 설계

### 9.1 지평별 성숙·표본 (예상)

| 지평 | 필요 거래일(추천일 → 결과일) | 60거래일 시점 라운드/arm | 픽/arm | 비고 |
| --- | --- | --- | --- | --- |
| 1h | 0 | ~420 | ~2,100 | 보조 지표(신호 반응성); 15:00 슬롯은 공식 종가 기준 30분 |
| 1d | 1 | ~413 | ~2,065 | 주 지평 후보 |
| 3d | 3 | ~399 | ~1,995 | 주 지평 후보 |
| 5d | 5 | ~385 | ~1,925 | 스윙 후보 |
| 10d | 10 | ~350 | ~1,750 | 감쇠 곡선 |
| 20d | 20 | ~280 | ~1,400 | 성숙: day 20(≈2027-01-29)부터, day 60 시점 40거래일 코호트 |

- 1차 중간 점검(30거래일, ≈2027-02-15): 20d 는 첫 10거래일 코호트(70라운드)만 — 탐색적 기술통계.
- **검정력(파일럿 실측 기반)**: 페어드 라운드 80% 검정력·양측 5% 기준 dz 0.20 → 197라운드(≈28거래일), dz 0.15 → 349라운드(≈50거래일), 60거래일(420라운드)이면 dz≈0.14. 적중률 +5%p 차이 검출에는 arm당 1,557픽(≈45거래일), +10%p는 389픽(≈11거래일). ICC 0.35~0.46 기준 60거래일 2,100픽의 실질 표본은 약 730~870.

### 9.2 매일 축적 파이프라인 (자동)

1. 09:00~15:00 KST 정시: `openai_experiment.yml` 이 Arm 1·Arm 1-NoNews 기록(`slot_*`, `benchmark`, `regime`, `protocol_track`), `stock_monitor.yml` 이 Arm 0 원장 기록, 폴리 루틴이 Arm 2 `research_log.jsonl` 기록(`slot_id`, `benchmark.ew50_return`, 공식 종가/NXT 구분).
2. 저녁: 집 PC `run_local_replay.py --json-schema --git-push` 가 Arm 1-L·1-L-NoNews 기록(소스 슬롯·벤치마크 상속).
3. 국내 16:00 마감: `snapshot_writer.py --market KR_CLOSE` 로 V3 스냅샷 저장(공식 종가/NXT 분리), `verify_reproducibility.py --write-manifest` 로 `data_manifest.json` 갱신·커밋.
4. 1·3·5·10·20거래일 결과는 해당 종가 성숙 시 `research_log.jsonl`·`arm0_ledger/evaluations.jsonl`·분석 패널에 반영한다.

### 9.3 검증 게이트 (`verify_reproducibility.py`, 2026-12-19 수리)

- **`overall_ok` 버그 수정**: `json_syntax`, `timestamp_unique`, `timestamp_monotonic`, `timestamp_present`, `snapshots_valid`, `v3_record_conformance` 중 하나라도 실패면 `overall_ok=False`(이전에는 스냅샷 FAIL 여도 True).
- `snapshots_valid`: V3 스냅샷은 엄격 검증(필수 키·price_basis·공식종가/NXT·EW-50). 2026년 12월 파일은 `legacy_v1`(보존, 오류 아님). 2027-01-04 이후 파일이 legacy_v1 이면 오류.
- `v3_record_conformance`: 2027-01-04~ 레코드에 `slot_id` 필수, arm 로그의 정상(`ok`) 레코드와 research_log 의 국내 정규장 레코드에 `ew50_return`(또는 `benchmark.ew50_return`) 필수.
- 매니페스트: `v3_gate.records`(V3 레코드 수·누락 목록), `snapshots.latest_benchmark`(최신 EW-50) 추가.

### 9.4 분석 스크립트 동결(사전 등록)

- 1차 컷오프(30거래일) 전에 확증 분석 스크립트(`analysis_q1.py` 계열)와 표 골격을 동결하고 SHA-256·매니페스트 커밋 해시를 부록에 남긴다(V1 진단 C-9).
- 자유도 통제: 1차 대비 사전 지정 + BH-FDR, 비용 시나리오 사전 고정, 지평·창 선택을 데이터 보고 바꾸지 않는다.

---

## 10. 리스크·한계 (사전 명시)

- 단일 시장(한국)·단일 모델쌍(gpt-5.4-mini, qwen2.5:14b)·단일 에이전트 → 일반화 제한.
- 60거래일은 시장 국면 하나(상승/하락)에 치우칠 수 있다 → 국면 층화·일 단위 클러스터로 완화, 한계 명시.
- Arm 2(블랙박스 에이전트)는 재현 불가 → 핵심 척추는 Arm 0·1·1-NoNews·1-L, Arm 2는 분리 절(부록 가능).
- 비용 모델은 0.20% 플랫(+민감도). 호가 스프레드·유동성 필터는 기록된 거래량·거래대금으로 사후 보완.
- V3-Alpha 는 탐색적 트랙이며 논문 확증 결론은 V3-Baseline 으로만 낸다.

---

## 11. 변경 이력

- 2026-12-19: V3 최초 작성. 슬롯 ID·EW-50·공식종가/NXT 분리·공통 평가/검증 게이트·V3-Alpha 분리 반영. 사용자 지시: "장기 데이터로 논문, 제대로 된 데이터를 모으자·적중률 개선 방안(사업화)" 및 "규칙 변경보다 60거래일+ 장기·일관 축적 최우선, 개선 변수는 원자료 필드로 기록".
