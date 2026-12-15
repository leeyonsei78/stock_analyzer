# 일일 주식 분석 일지 (Word)

하루치 주식 1시간 단위 추천·1시간 검증 기록을 Word(.docx)로 정리해 날짜별로 보관한다.
재현성 심사 때 "그 날 무엇을 왜 골랐고 결과가 어땠는지"를 원자료(research_log.jsonl)와 함께 제시하는 입증 자료다.

- 생성: `python3 research/build_daily_docx.py --date YYYY-MM-DD` (또는 `--all`, `--latest`)
- 파일: `YYYY-MM-DD_stock_daily.docx`
- 담는 것: 시장 요약(국내·해외), 시간대별 Track A/B 추천(종목·의견·기준가·근거), 1시간 검증(방향·실수익/방어·평균·Alpha), 다일 종가 검증, 데이터 지문(레코드·스냅샷 SHA-256)
- 자동화: 평일 16:30 예약 실행(「📝 주식 일일 일지 워드 반영」)이 그날 KR 마감까지 끝난 뒤 생성해 `main`에 커밋한다.

## 관련: 주식 분석 아카이브 미니앱
`python3 research/build_stock_archive.py --write`로 `mini-apps/stock-archive/index.html`(미니앱 「📈 주식 분석 아카이브」)의 내장 JSON을 갱신한다. 국내/국외 탭으로 날짜별·시간대별 추천과 1시간 검증, 적중률 패턴을 본다.
