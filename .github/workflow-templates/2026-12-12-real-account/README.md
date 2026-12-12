# 2026-12-12 — openai_experiment.yml 교체본 (KIS 실계좌 수급 가집계 입력)

Pickle의 GitHub App에는 워크플로 파일(`.github/workflows/`) 쓰기 권한이 없어, 코드 변경은
자동으로 푸시했지만 **이 워크플로 1개만은 GitHub 웹에서 직접 반영**해야 합니다.

## 해야 할 일 (파일 1개, 약 1분)

1. https://github.com/leeyonsei78/stock_analyzer/edit/main/.github/workflows/openai_experiment.yml
2. 편집창 내용을 모두 지우고, 이 폴더의 `openai_experiment.yml` 내용을 그대로 붙여 넣기
3. `Commit changes`

## 실제로 달라진 부분 (핵심은 2줄)

```diff
       - name: Run gpt-5.4-mini experiment
         env:
           OPENAI_API_KEY: ${{ secrets.OPENAI_API_KEY }}
+          # 2026-12-12: 장중 외인·기관 수급 가집계(TR HHPTJ04160200, 실계좌 조회 전용)
+          KIS_APP_KEY: ${{ secrets.KIS_APP_KEY }}
+          KIS_APP_SECRET: ${{ secrets.KIS_APP_SECRET }}
+          # (선택) stock-monitor와 같은 Supabase 토큰 캐시 재사용 — 없으면 발급으로 폴백
+          SUPABASE_URL: ${{ secrets.SUPABASE_URL }}
+          SUPABASE_KEY: ${{ secrets.SUPABASE_KEY }}
           DRY_RUN: ${{ inputs.dry_run }}
```

> `SUPABASE_URL`/`SUPABASE_KEY`를 이 저장소 Secrets에도 넣어 두면 `stock-monitor`가 이미 발급한
> KIS 토큰을 그대로 재사용해 **매시간 새 토큰 발급(=KIS 알림톡 발송)을 피할 수 있습니다.**
> 없어도 실험은 정상 동작합니다(토큰 발급으로 자동 폴백).

(부가: artifact 목록에 `last_payload_nonews.json` 추가 — 뉴스 제외 arm의 dry-run 결과도 함께 보관)

## Secrets 확인

`stock_analyzer` 저장소 → Settings → Secrets and variables → Actions 에
`KIS_APP_KEY`, `KIS_APP_SECRET` 이 있어야 합니다(이미 등록하셨으면 그대로 사용).
없어도 실험은 정상 실행되며, 수급 가집계만 "미제공"으로 내려갑니다(로그 `supply_data_included=false`).

## 반영 확인

Actions → **OpenAI Fixed-API Experiment (gpt-5.4-mini)** → `Run workflow` → `dry_run = true`
로그에 `[info] 장중 수급 가집계 수집: 50/50종목 (입력시각 13:20, token=issued)` 처럼 찍히면 성공입니다.
장외·주말에는 `장중 수급 가집계 미제공 — 사유: outside_market_hours ...` 가 정상입니다.
