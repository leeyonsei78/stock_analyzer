# 집 PC 로컬 LLM 재주입 가이드 (Arm 1-L)

그날 낮에 쌓인 `gpt-5.4-mini` 스냅샷(당시 실제 전송한 프롬프트 원문)을 집 PC의 로컬 LLM에
**그대로 다시 넣어** 결과를 누적 기록합니다. 새로 시세를 수집하지 않으므로 미래 정보가 섞일 수 없고
(look-ahead bias 0), 두 모델이 **완전히 같은 입력**을 받은 상태에서 비교됩니다.

- 스크립트: `research/run_local_replay.py` (표준 라이브러리만 사용 — 추가 설치 없음)
- 원본 스냅샷: `research/data/openai_gpt54mini_log.jsonl`
- 결과 누적: `research/data/local_llm_log.jsonl`

---

## 1. 최초 1회 준비 (10~20분 + 모델 다운로드 시간)

아래 명령은 모두 **저장소 폴더 안에서** 실행합니다(예: `C:\Users\leej\stock_analyzer`).

### 1-1. Python 확인
```powershell
python --version
```
`3.9` 이상이면 됩니다. `python`이 없다고 나오면 `py --version` 을 시도하고, 둘 다 없으면
https://www.python.org/downloads/ 에서 설치하세요(설치 시 "Add python.exe to PATH" 체크).

### 1-2. 저장소 받기 (이미 받아 두었으면 최신화만)
```powershell
git clone https://github.com/leeyonsei78/stock_analyzer.git
cd stock_analyzer

# 이미 폴더가 있으면
git pull --rebase origin main
```

### 1-3. Ollama 설치
https://ollama.com/download 에서 Windows용 설치 파일을 받아 설치합니다.
(macOS·Linux도 같은 페이지에서 설치)

### 1-4. 14B 모델 받기 (약 9GB 다운로드)
```powershell
ollama pull qwen2.5:14b
```
- 집 PC는 VRAM 6GB라 14B 모델 전체가 GPU에 올라가지 않고 **RAM 32GB로 일부를 나눠** 돌아갑니다. 느리지만 정상 동작합니다.
- 더 빠르게 돌리고 싶으면 7~8B 모델도 됩니다(모델명이 로그에 남으므로 다른 arm으로 구분됨):
  ```powershell
  ollama pull qwen2.5:7b-instruct     # 약 4.7GB
  ollama pull exaone3.5:7.8b          # 약 4.8GB, 한국어 특화
  ```

### 1-5. 컨텍스트 길이 늘리기 — **꼭 하세요**
프롬프트가 약 5,000토큰인데 Ollama 기본 컨텍스트는 4,096토큰입니다. 그대로 두면 입력이 잘려
비교가 무효가 되므로, 스크립트가 실행을 중단합니다.

```powershell
# Windows PowerShell
setx OLLAMA_CONTEXT_LENGTH 8192
```
그다음 **Ollama를 완전히 종료**하고 다시 실행합니다. 트레이(작업표시줄 오른쪽 아래)의 알파카 아이콘
→ 우클릭 → Quit Ollama → 시작 메뉴에서 Ollama 다시 실행.

```bash
# macOS / Linux
export OLLAMA_CONTEXT_LENGTH=8192
#  · macOS 앱: 설정에서 재시작, CLI: `ollama serve` 를 새 셸에서 다시 시작
```

### 1-6. 연결·모델 확인
```powershell
python research/run_local_replay.py --list-models
```
```
[models] http://localhost:11434/v1 — 1개
  - qwen2.5:14b  ← 이번 실행에 사용
```

### 1-7. 첫 1건만 시험 실행 (10분 정도 걸릴 수 있음)
```powershell
python research/run_local_replay.py --limit 1
```
정상이라면 이런 줄이 보입니다.
```
[info] 모델 컨텍스트 8,192 토큰 / 프롬프트 추정 5,572 토큰
[1/1] 20261201T140111+0900-gpt-5.4-mini 재주입 시작 (프롬프트 8,341자)
  [ok] 382.5s 파싱=code_fence 픽=5 규칙위반=0
```
`모델 컨텍스트`가 `프롬프트 추정`보다 커야 정상입니다. `[ok]`가 나오면 준비 끝.

---

## 2. 실행 명령어 한 줄 (수동)

저장소 폴더에서:
```powershell
python research/run_local_replay.py --json-schema --git-push
```

이 한 줄이 하는 일
1. `openai_gpt54mini_log.jsonl`에서 아직 로컬로 돌리지 않은 스냅샷만 골라 순서대로 재주입
2. `(source_run_id, model)` 조합으로 이미 기록된 건은 자동으로 건너뜀 (몇 번을 실행해도 중복 없음)
3. 출력은 `[출력 스키마]` 그대로(`market_view` + `picks` 5개) 강제 — 프롬프트는 그대로
4. 결과를 `research/data/local_llm_log.jsonl`에 한 줄씩 누적
5. 끝나면 그 로그만 자동 커밋·푸시 (`data(local-llm): ...`)

**그날 것만** 돌리고 싶으면:
```powershell
python research/run_local_replay.py --date 2026-12-01 --git-push
```

**모델을 바꿔서** 돌리려면(모델별로 따로 쌓입니다):
```powershell
python research/run_local_replay.py --model exaone3.5:7.8b --git-push
```

### 예상 소요 시간 (VRAM 6GB / RAM 32GB, 14B Q4)
| 항목 | 시간 |
| --- | --- |
| 첫 모델 로딩 | 1~3분 |
| 1건(프롬프트 5천 토큰 + 출력 700토큰) | 5~10분 |
| 하루치 4~6건 | 30~60분 |
| 한 주치 40~50건 일괄(토요일, 두 팔 합쳐 80~100건) | 기록된 실측 중간값 3분/건 → 4~5시간 |

- Ollama는 모델을 메모리에 5분간 유지합니다. 연속 실행이면 두 번째부터 빠릅니다.
  더 오래 유지하려면 `setx OLLAMA_KEEP_ALIVE 30m` 후 Ollama 재시작.
- 도중에 `Ctrl+C`로 멈춰도 **이미 기록된 건은 그대로 남습니다.** 다음 실행에서 나머지만 이어서 돕니다.
- 밤에 켜 두고 자기 전에 한 번 돌리는 방식이 편합니다.

### 자동 실행 — 한 번에 두 팔 돌리기 (Windows)

저장소 루트의 `run_local_all.bat` 이 세 단계를 연달아 돌립니다.

| 단계 | 하는 일 |
| --- | --- |
| 1/3 | `git pull --rebase` — 최신 Arm 1 스냅샷 받기 |
| 2/3 | `run_local_replay.py --model qwen2.5:14b --json-schema` — **뉴스 포함** |
| 3/3 | `run_local_replay.py --model qwen2.5:14b --json-schema --no-news` — **뉴스 제외** |

`--json-schema` 는 프롬프트(system/user)를 한 글자도 바꾸지 않고, 모델이 뱉는 **JSON의 뼈대만**
서버 단에서 강제합니다(Ollama 0.5+ 의 `response_format={"type":"json_schema"}`).
스키마는 프롬프트의 `[출력 스키마]` 와 1:1입니다 — `market_view`(문자열) + `picks` 정확히 5개,
`rank`(1~5 정수)·`ticker`·`name`·`action`(`매수(분할)`/`관망` enum)·`confidence`(0~1)·`rationale`·`risk`.
이전의 `--json-mode`(`json_object`)는 "아무 JSON"만 허용해서, `qwen2.5:14b` 가 `picks` 대신
`selected_stocks`·`종목들` 같은 키를 만들며 형식 실패(`invalid`)를 냈습니다(2026-12-03 전량 실패의 원인).
서버가 `json_schema` 를 거부하면 스크립트가 `json_object` 로 한 번 낮춰 재시도하고, 그 사실을
로그의 `response_format_mode: "json_schema->json_object"` 와 `parameter_adjustments` 에 남깁니다.

두 번의 실행 모두 `--git-push` 로 끝나 로그를 자동 커밋·푸시합니다. 종료 코드는 `0`(둘 다 정상),
`3`(로그는 저장됐지만 푸시 실패), `1`(실행 실패), `2`(설정/사용 오류)입니다.

- 사람이 직접 돌릴 때: `run_local_all.bat` 더블클릭 (끝나고 창이 멈춰 결과를 볼 수 있음)
- 작업 스케줄러가 돌릴 때: `run_local_all.bat --nopause`

매주 **토요일 07:00** 자동 등록(작업 이름 `StockAnalyzer_LocalLLM`):
```powershell
git pull
research\setup_auto_task.bat
```
`research/setup_auto_task.ps1` 이 `cmd.exe /c "…\run_local_all.bat" --nopause` 를 실행하는 작업을
등록합니다. 그 주(월~금)에 쌓인 스냅샷을 한 번에 모아 돌리므로 제한 시간은 두 팔을 합쳐 **10시간**입니다
(실측 14B 1건 2~5분 기준 한 주치 80~100건이 4~5시간 — 재시도·오류건까지 넉넉).
토요일 아침을 놓쳤으면 PC 를 켤 때(`StartWhenAvailable`) 자동으로 한 번 실행하고,
토요일에 다 못 끝냈으면 일요일에 `run_local_all.bat` 을 직접 실행하세요 — 이미 기록된 건은 건너뛰고
남은 것만 이어서 돕니다.
이미 같은 이름의 작업이 있으면 새 설정으로 덮어씁니다(`-Force`).

---

## 3. 자주 나는 문제

| 증상 | 원인 / 해결 |
| --- | --- |
| `연결하지 못했습니다 ... Connection refused` | Ollama가 꺼져 있음 → Ollama 앱 실행 또는 `ollama serve`. 다른 포트면 `--base-url http://localhost:11434/v1` |
| `'qwen2.5:14b' 모델이 서버에 없습니다` | `ollama pull qwen2.5:14b` 로 설치. 목록에 보이는 이름을 `--model` 로 지정 |
| `컨텍스트가 부족합니다` | 1-5의 `OLLAMA_CONTEXT_LENGTH 8192` 설정 후 Ollama 완전 재시작 |
| `파싱=repaired_truncated`, 픽 수 부족 | 모델이 말을 길게 늘어놓다 잘림 → 정상 기록(형식 실패로 집계). `--max-tokens 3000` 으로 늘려 재실행 가능 |
| `status: invalid` (예: action 값이 `매수`) | 로컬 모델이 규칙 표기를 못 맞춘 것. 규칙 위반이 아니라 **형식 실패**로 따로 기록되며, 그대로 두고 집계에서 구분 |
| 매우 느림(1건 15분 이상) | 14B를 CPU로 도는 중. 7~8B 모델로 바꾸거나 `--limit` 로 나눠 실행 |
| `git push` 실패 | 로그는 이미 저장됨. 안내에 찍히는 `git add/commit/pull/push` 4줄을 직접 실행. 인증 문제면 `gh auth login` |

---

## 4. 결과 확인

```powershell
# 최근 5건 요약
python -c "import json;[print(r['timestamp_kst'], r['model'], r['status'], r['source_run_id'], len(r['picks_snapshot']), r['latency_ms']) for r in [json.loads(l) for l in open('research/data/local_llm_log.jsonl',encoding='utf-8')][-5:]]"
```

로그 한 줄에 담기는 것

| 필드 | 의미 |
| --- | --- |
| `source_run_id` | 어떤 Arm 1 스냅샷을 재주입했는지(원본 로그와 1:1 연결) |
| `source_timestamp_kst` | 그 스냅샷의 원래 시각 |
| `model`, `model_reported` | 지정한 모델명 / 서버가 보고한 모델명 |
| `prompt_sha256`, `prompt_sha256_recomputed` | 원본 프롬프트 해시와 재계산 해시(같아야 공정 비교 성립) |
| `latency_ms`, `tokens_per_sec`, `usage` | 응답 시간·속도·토큰 사용량 |
| `parse_strategy`, `parse_error` | JSON을 어떻게 뽑았는지(`code_fence`/`embedded`/`repaired_truncated`)와 실패 사유 |
| `response_format_mode` | 출력 뼈대 모드: `json_schema`(스키마 강제) / `json_object` / `none` / `json_schema->json_object`(서버가 스키마 거부해 자동 폴백) |
| `parsed`, `response_content` | 파싱 결과와 모델이 뱉은 원문 전체 |
| `validation.rule_violations`, `rule_violations` | 5종목·유니버스·action 규칙 위반(예: +4% 과열 종목 매수) |
| `status` | `ok` / `invalid`(형식·규칙 검증 실패) / `parse_error`(JSON 없음) |
| `parameters_*`, `context_window` | 요청/전송 파라미터, 모델 컨텍스트 길이 |

**규칙**: `local_llm_log.jsonl`은 append-only 입니다. 직접 편집하지 말고, 잘못된 건은 `--force`로
다시 실행해 새 줄을 남기세요(분석 시 `timestamp_kst` 최신 것을 쓰거나 `--force` 기록을 명시적으로 구분).

예외(기록해 둔 1건): 2026-12-03 저녁에 `--json-schema` 로 바꾸기 전에 돌린 `2026-12-03` 실패 기록
(뉴스 포함 3건: `13:01`·`14:00`·`16:01`, 뉴스 제외 7건 전부)은 `(source_run_id, model)` 기준으로 이미
"처리됨"으로 잡혀 재실행이 막히므로, 그 날짜의 실패 줄만 지워 같은 날 다시 돌게 했습니다.
지운 줄은 `--json-schema` 이전(`json_object`)의 형식 실패 증거로 git 히스토리에 그대로 남아 있습니다
(`git show 080ef38:research/data/local_llm_nonews_log.jsonl`, `git log -p research/data/local_llm_log.jsonl`).
2026-12-01·2026-12-02 기록은 손대지 않았습니다.

---

## 5. 한눈에 보는 옵션

| 옵션 | 설명 |
| --- | --- |
| `--model qwen2.5:14b` | 모델 ID (기본값. 환경변수 `LOCAL_LLM_MODEL`) |
| `--base-url http://localhost:11434/v1` | 엔드포인트 (환경변수 `LOCAL_LLM_BASE_URL`) |
| `--api-key ollama` | 로컬 서버는 아무 값이나 허용 (환경변수 `LOCAL_LLM_API_KEY`) |
| `--date 2026-12-01` | 그날(KST) 스냅샷만 |
| `--only-run-id <id>` | 특정 스냅샷만 |
| `--limit N` | 최대 N건 |
| `--force` | 이미 기록된 조합도 다시 실행(중복 줄이 생김) |
| `--dry-run` | 실행 대상만 확인(호출 없음) |
| `--list-models` | 서버에 설치된 모델 확인 |
| `--git-push` | 끝나면 로그 자동 커밋·푸시 |
| `--max-tokens`, `--timeout`, `--retries` | 출력 상한(기본 2000), 호출 타임아웃(기본 600초), 재시도(기본 2) |
| `--json-schema` | `response_format={"type":"json_schema"}` 로 출력 뼈대(`market_view`+`picks` 5개) 강제 — **권장** |
| `--json-mode` | `response_format={"type":"json_object"}` 전송(서버가 지원할 때. 키 구조는 보장하지 않음) |
| `--no-preflight` | 모델·컨텍스트 사전 점검 생략(권장하지 않음) |

파라미터는 **temperature 0.0 / seed 42 / max_tokens 2000** 으로 고정되어 있고, 바꾸면 로그에
`parameters_modified_from_track_default: true` 가 남습니다(논문용 기본값은 건드리지 마세요).
