# 원시 시세 스냅샷 (Raw Market Snapshots)

이 폴더는 **매 정시·마감 시점에 수집한 원시 시세를 그대로 보존**하는 곳입니다.
연구 로그(`../*.jsonl`)의 픽·검증 기록이 사후에 다시 쓰이지 않았다는 사실을
"그 시각에 실제로 무엇을 보고 판단했는가"라는 독립 증거로 뒷받침합니다.

`EXPERIMENT_PROTOCOL.md` §10(데이터 무결성 및 사후 조작 방지)에 따라,
앞으로의 모든 정시 실행은 픽을 확정하기 **전에** 스냅샷 1개를 이 폴더에 남기고
같은 커밋에서 Git에 기록합니다. 커밋 시각이 곧 수집 시각의 상한이므로
look-ahead bias(미래 정보 사용) 주장을 데이터로 반박할 수 있습니다.

## 파일 배치 규칙

```
research/data/snapshots/YYYY-MM-DD/HHMM_{MARKET}.json
```

| 예시 | 의미 |
| --- | --- |
| `2026-12-08/0900_KRX.json` | 2026-12-08 09:00 KST 국내 정규장 정시 스냅샷 |
| `2026-12-08/0800_KRX_PREMARKET.json` | 국내 프리마켓(08:00) |
| `2026-12-08/1600_KRX_CLOSE.json` | 국내 마감(16:00) |
| `2026-12-08/2300_US.json` | 미국 정규장 정시 |
| `2026-12-09/0600_US_CLOSE.json` | 미국 마감(06:00 KST) |

`MARKET` 값은 연구 로그의 `market` 필드와 동일한 문자열을 쓴다
(`KRX_PREMARKET`, `KR_REGULAR`, `KR_CLOSE`, `US`, `US_REGULAR`, `US_CLOSE`).
시각(HHMM)은 **KST** 기준이며 24시간제다.

## JSON 스키마 (필수 키)

```json
{
  "snapshot_id": "2026-12-08T09:00:00+09:00_KRX",
  "captured_at_kst": "2026-12-08T09:00:00+09:00",
  "market": "KR_REGULAR",
  "source": "stock-monitor / collect_market_data",
  "indices": {
    "KOSPI":  {"price": 5221.17, "chg_pct": 0.31},
    "KOSDAQ": {"price": 736.55,  "chg_pct": -0.12}
  },
  "quotes": {
    "005930": {"name": "삼성전자", "price": 191100, "chg_pct": 1.24, "volume": 8123456},
    "000660": {"name": "SK하이닉스", "price": 233000, "chg_pct": -0.42, "volume": 3210987}
  },
  "news": ["헤드라인 원문 1", "헤드라인 원문 2"],
  "universe_sha256": "research/universe_50.json 의 SHA-256",
  "prompt_version": "v2-alpha-filter"
}
```

- `quotes` 는 해당 트랙에서 관측한 종목 전체를 담는다(Track B는 `universe_50.json` 50종목).
  값은 **수집 시점의 원본 그대로**이며, 반올림·보정·사후 수정을 하지 않는다.
- `news` 는 프롬프트에 실제 주입한 헤드라인 원문이다(없으면 빈 배열).
- `universe_sha256` 은 그 시점 `research/universe_50.json` 의 해시로, 유니버스가
  몰래 바뀌지 않았음을 보여 준다.

## 무결성 연결

- `python3 research/verify_reproducibility.py` 는 이 폴더의 모든 `*.json` 을 읽어
  문법 오류·필수 키 누락을 확인하고, 파일별 SHA-256 을 `../data_manifest.json` 에 남긴다.
- 매니페스트의 해시와 Git 커밋 이력이 함께 있으면, 스냅샷이 언제 생성되었고
  이후 변경되지 않았음을 제3자가 검증할 수 있다.

## 주의

- 스냅샷 파일은 **추가 전용**이다. 오류가 있어도 기존 파일을 고치지 않고,
  정정이 필요하면 사유를 `research/notes.md` 에 적고 새 스냅샷을 추가한다.
- 이 폴더에는 README.md 외에 손으로 만든 파일을 두지 않는다(자동 수집 산출물만).
- 용량 관리를 위해 종목별 시세는 소수점 자릿수를 늘리지 않는다(수집값 그대로).
