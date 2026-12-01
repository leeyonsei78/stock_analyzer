# Look-Ahead-Free Hourly Stock Analysis & Alpha Evaluation (KRX + US)

실시간 전향적(Look-ahead-free) 1시간 단위 주식 추천 및 사후 검증 연구 로그 저장소입니다.

## 연구 목적
- **데이터 누수 차단**: 과거 백테스트가 아닌, 실제 장중 매 정시에 추천을 기록·고정한 뒤 1시간 뒤 및 익일 실제 시세로 사후 검증합니다.
- **한·미 이중 시장 연계**: 국내(프리마켓·정규장 08:00~16:00 KST)와 미국(프리마켓·정규장 21:00~06:00 KST)을 연속 추적합니다.
- **Alpha vs. Beta 분리**: 추천 5종목의 단순 수익률뿐 아니라 동일 시간대 시장 지수(KOSPI/KOSDAQ, S&P500/NASDAQ) 변동률 대비 초과수익(Alpha)과 거래비용(+0.2%) 차감 후 순수익을 함께 기록합니다.
- **3-Arm 비교**: 전통 퀀트(`stock-monitor`) vs 고정 API(`gpt-5.4-mini`) vs 자율형 에이전트. 설계는 `EXPERIMENT_PROTOCOL.md` §2 참고.

## 디렉터리 구조
- `EXPERIMENT_PROTOCOL.md` — 사전 등록(pre-registration) 프로토콜: 3-Arm 설계, 평가 지표, 재현성 보장
- `prompts/` — 실험에 적용된 규칙/프롬프트 버전 스냅샷 (`v2-alpha-filter.md` 등)
- `run_openai_experiment.py` — **Arm 1(`gpt-5.4-mini`) 1회 실행 스크립트** (표준 라이브러리만 사용)
- `workflows/openai_experiment.yml` — Arm 1 자동 실행 워크플로 **템플릿**(사용자가 `.github/workflows/`로 복사)
- `tests/` — 오프라인 단위 테스트(네트워크 불필요, mock OpenAI 서버 사용)
- `universe_50.json` — Track B 고정 50종목 풀(2026-12-01 `watchlist_20.json`에서 확장, `stock-monitor`의 `monitor.watchlist`와 동일)
- `watchlist_20.json` — 이전 Track B 풀(20종목, 2026-11-30까지 사용 — 기록 재현용으로 보존)
- `data/research_log.jsonl` — 매 정시 추천·검증·비교 지수·참고 뉴스 헤드라인의 구조화된 JSONL 로그
- `data/openai_gpt54mini_log.jsonl` — Arm 1 실행 로그(프롬프트 전문·응답 원문·토큰 사용량·파라미터)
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

# 5) 테스트
python -m unittest discover -s research/tests -v
```

- 고정 파라미터(동결): `model="gpt-5.4-mini"`, `temperature=0.0`, `seed=42`(지원 시), `response_format={"type":"json_object"}`. CLI로 바꿀 수 없습니다.
- 종료코드: `0` 정상(dry-run 포함), `1` 키 없음/수집 실패/API 오류/응답 검증 실패, `2` 입력 파일 오류.
- 로그 1줄에는 `system_prompt`·`user_prompt` 전문, `raw_response`, `usage`, `determinism`, `parameter_adjustments`, `validation`(규칙 위반 포함)이 모두 들어가 논문 심사용 리플레이 근거로 쓸 수 있습니다.

### 자동 실행 (평일 09:00~15:00 KST 정시)
`research/workflows/openai_experiment.yml` 을 GitHub 웹에서 `.github/workflows/openai_experiment.yml` 로 복사한 뒤
`OPENAI_API_KEY` Secret만 등록하면 됩니다(이 저장소의 GitHub App에는 `workflows` 권한이 없어 템플릿으로 둡니다).
