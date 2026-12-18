# Look-Ahead-Free Hourly Stock Analysis & Alpha Evaluation (KRX + US)

실시간 전향적(Look-ahead-free) 1시간 단위 주식 추천 및 사후 검증 연구 로그 저장소입니다.

## 연구 목적
- **데이터 누수 차단**: 과거 백테스트가 아닌, 실제 장중 매 정시에 추천을 기록·고정한 뒤 1시간 뒤 및 익일 실제 시세로 사후 검증합니다.
- **한·미 이중 시장 연계**: 국내(프리마켓·정규장 08:00~16:00 KST)와 미국(프리마켓·정규장 21:00~06:00 KST)을 연속 추적합니다.
- **Alpha vs. Beta 분리**: 추천 5종목의 단순 수익률뿐 아니라 동일 시간대 시장 지수(KOSPI/KOSDAQ, S&P500/NASDAQ) 변동률 대비 초과수익(Alpha)과 거래비용(+0.2%) 차감 후 순수익을 함께 기록합니다.
- **3-Arm 비교**: 전통 퀀트(`stock-monitor`) vs 고정 API(`gpt-5.4-mini`) vs 자율형 에이전트. 설계는 `EXPERIMENT_PROTOCOL.md` §2 참고.

## 디렉터리 구조
- `EXPERIMENT_PROTOCOL.md` — 2026-12 파일럿(V1/V2) 사전 등록 프로토콜(보관)
- `EXPERIMENT_PROTOCOL_V3.md` — **2027-01-04~ V3 본 실험 프로토콜** (60거래일 · slot_id · EW-50 · 공식종가/NXT 분리 · V3-Baseline/Alpha 분리)
- `slot_utils.py` · `ew_benchmark.py` · `snapshot_writer.py` · `eval_common.py` — V3 공통 유틸:
  슬롯 ID, EW-50 동일가중 벤치마크·레짐 원자료, V3 스냅샷 작성·검증, 전 arm 공통 평가 회계(추격매수 위반·관망 회계·형식 실패)
- `prompts/` — 실험에 적용된 규칙/프롬프트 버전 스냅샷 (`v2-alpha-filter.md` 등)
- `run_openai_experiment.py` — **Arm 1(`gpt-5.4-mini`) 1회 실행 스크립트** (표준 라이브러리만 사용)
- `run_local_replay.py` — **Arm 1-L(집 PC 로컬 LLM) 스냅샷 재주입 스크립트** (표준 라이브러리만 사용)
- `LOCAL_REPLAY_GUIDE.md` — 집 PC 최초 1회 준비 + 수동 한 줄 실행, 토요일 07:00 자동 등록 안내
- `workflows/openai_experiment.yml` — Arm 1 자동 실행 워크플로 **템플릿**(사용자가 `.github/workflows/`로 복사)
- `tests/` — 오프라인 단위 테스트(네트워크 불필요, mock OpenAI 서버 사용)
- `universe_50.json` — Track B 고정 50종목 풀(2026-12-01 `watchlist_20.json`에서 확장, `stock-monitor`의 `monitor.watchlist`와 동일)
- `watchlist_20.json` — 이전 Track B 풀(20종목, 2026-11-30까지 사용 — 기록 재현용으로 보존)
- `data/research_log.jsonl` — 매 정시 추천·검증·비교 지수·참고 뉴스 헤드라인의 구조화된 JSONL 로그
- `data/openai_gpt54mini_log.jsonl` — Arm 1 실행 로그(프롬프트 전문·응답 원문·토큰 사용량·파라미터)
- `data/local_llm_log.jsonl` — Arm 1-L 로컬 LLM 재주입 로그(스냅샷별 1줄, 누적)
- `notes.md` — 일자별 요약 및 추적 기록

## Arm 1: `gpt-5.4-mini` 고정 API 실험 실행

### 키 설정
`.env`(저장소 루트, git 제외) 또는 환경변수로 지정합니다.

```
OPENAI_API_KEY=sk-...
```

GitHub Actions에서는 `Settings → Secrets and variables → Actions → New repository secret` 에
`OPENAI_API_KEY` 를 등록하면 됩니다.

### 실행
```bash
# 1) 키 없이 수집 + 프롬프트 조립만 확인 (로그 기록 없음, 종료코드 0)
python research/run_openai_experiment.py --dry-run

# 2) 실제 1회 실행 (API 호출 → data/openai_gpt54mini_log.jsonl 에 1줄 append)
python research/run_openai_experiment.py

# 3) 프롬프트 전문 확인
python research/run_openai_experiment.py --dry-run --print-prompt

# 4) Deterministic Replay: 과거 로그의 입력을 그대로 재주입해 결과 재현 검증
python research/run_openai_experiment.py --replay
python research/run_openai_experiment.py --replay-run-id 20261201T090005+0900-gpt-5.4-mini

# 5) 순수 수치 조건 실행 (--no-news: 뉴스 수집·프롬프트 주입 제외 → data/openai_gpt54mini_nonews_log.jsonl 기록)
python research/run_openai_experiment.py --no-news --dry-run
python research/run_openai_experiment.py --no-news

# 6) 테스트
python -m unittest discover -s research/tests -v
```

- 고정 파라미터(동결): `model="gpt-5.4-mini"`, `temperature=0.0`, `seed=42`(지원 시), `response_format={"type":"json_object"}`. CLI로 바꿀 수 없습니다.
- 종료코드: `0` 정상(dry-run 포함), `1` 키 없음/수집 실패/API 오류/응답 검증 실패, `2` 입력 파일 오류.
- 로그 1줄에는 `system_prompt`·`user_prompt` 전문, `raw_response`, `usage`, `determinism`, `parameter_adjustments`, `validation`(규칙 위반 포함)이 모두 들어가 논문 심사용 리플레이 근거로 쓸 수 있습니다.

### 자동 실행 (평일 09:00~15:00 KST 정시)
`research/workflows/openai_experiment.yml` 을 GitHub 웹에서 `.github/workflows/openai_experiment.yml` 로 복사한 뒤
`OPENAI_API_KEY` Secret만 등록하면 됩니다(이 저장소의 GitHub App에는 `workflows` 권한이 없어 템플릿으로 둡니다).

## Arm 1-L: 집 PC 로컬 LLM 재주입 (`T1-Local-OpenWeight`)

Arm 1이 실제 전송한 프롬프트 원문을 그대로 로컬 LLM(Ollama, 14B 등)에 다시 넣어 **입력이 동일한 상태에서 모델 교체 효과**만 비교합니다.
새로 시세를 수집하지 않으므로 look-ahead bias가 없고, `prompt_sha256` 일치 여부를 레코드마다 남깁니다.

준비·실행 방법은 **[`LOCAL_REPLAY_GUIDE.md`](LOCAL_REPLAY_GUIDE.md)** 를 그대로 따라 하면 됩니다. 요약하면:

```bash
# 최초 1회
ollama pull qwen2.5:14b
#  Ollama 컨텍스트를 8,192 이상으로: setx OLLAMA_CONTEXT_LENGTH 8192 → Ollama 재시작
python research/run_local_replay.py --list-models
python research/run_local_replay.py --limit 1

# 한 번에 돌리기 (미실행 스냅샷만 자동 실행 + 커밋·푸시)
#  자동 등록은 매주 토요일 07:00, 한 주치를 모아 일괄 실행
python research/run_local_replay.py --git-push

# 확인용
python research/run_local_replay.py --dry-run        # 실행 대상만 보기
python research/run_local_replay.py --date 2026-12-01 --git-push
```

- 중복 방지: `(source_run_id, model)` 조합으로 이미 기록된 스냅샷은 자동 skip(모델을 바꾸면 별도 기록).
- 출력 형식이 흔들리는 로컬 모델을 위해 코드펜스·설명문·잘린 JSON까지 파싱을 시도하고, `parse_strategy`·`parse_error`·`status`(`ok`/`invalid`/`parse_error`)로 남깁니다.
- 규칙 검증(5종목·유니버스·`매수(분할)`/`관망`·`+4%` 추격매수 필터)은 `run_openai_experiment.py`의 `validate_response`를 그대로 재사용합니다.
- 종료코드: `0` 정상, `1` 실행 실패(기록 안 함 → 다음 실행에서 재시도), `2` 설정 오류(모델 미설치·컨텍스트 부족), `3` 로그는 저장됐지만 git push 실패.
