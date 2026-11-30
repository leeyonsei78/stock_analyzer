# Look-Ahead-Free Hourly Stock Analysis & Alpha Evaluation (KRX + US)

실시간 전향적(Look-ahead-free) 1시간 단위 주식 추천 및 사후 검증 연구 로그 저장소입니다.

## 연구 목적
- **데이터 누수 차단**: 과거 백테스트가 아닌, 실제 장중 매 정시에 추천을 기록·고정한 뒤 1시간 뒤 및 익일 실제 시세로 사후 검증합니다.
- **한·미 이중 시장 연계**: 국내(프리마켓·정규장 08:00~16:00 KST)와 미국(프리마켓·정규장 21:00~06:00 KST)을 연속 추적합니다.
- **Alpha vs. Beta 분리**: 추천 5종목의 단순 수익률뿐 아니라 동일 시간대 시장 지수(KOSPI/KOSDAQ, S&P500/NASDAQ) 변동률 대비 초과수익(Alpha)과 거래비용(+0.2%) 차감 후 순수익을 함께 기록합니다.

## 디렉터리 구조
- `prompts/` — 실험에 적용된 규칙/프롬프트 버전 스냅샷 (`v2-alpha-filter.md` 등)
- `universe_50.json` — Track B 고정 50종목 풀(2026-12-01 `watchlist_20.json`에서 확장, `stock-monitor`의 `monitor.watchlist`와 동일)
- `watchlist_20.json` — 이전 Track B 풀(20종목, 2026-11-30까지 사용 — 기록 재현용으로 보존)
- `data/research_log.jsonl` — 매 정시 추천·검증·비교 지수·참고 뉴스 헤드라인의 구조화된 JSONL 로그
- `notes.md` — 일자별 요약 및 추적 기록
