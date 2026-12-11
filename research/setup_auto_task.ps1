# Windows 작업 스케줄러 자동 등록 스크립트
#   등록 대상: StockAnalyzer_LocalLLM  ->  저장소 루트의 run_local_all.bat --nopause
#   실행 내용: [1/3] git pull --rebase
#              [2/3] 로컬 LLM 재주입 (뉴스 포함)  --model qwen2.5:14b --json-schema
#              [3/3] 로컬 LLM 재주입 (뉴스 제외)  --model qwen2.5:14b --json-schema --no-news
#   매주 토요일 07:00 실행, 토요일 아침을 놓쳤으면 PC 를 켜자마자 한 번 실행합니다 (StartWhenAvailable).
#   한 주(월~금)치 스냅샷을 모아 일괄 재주입하므로 제한 시간은 10시간입니다.
$ErrorActionPreference = "Stop"

$TaskName  = "StockAnalyzer_LocalLLM"
$RepoRoot  = Split-Path -Parent $PSScriptRoot
$RunnerBat = Join-Path $RepoRoot "run_local_all.bat"

Write-Host ""
Write-Host "[1/3] 대상 확인" -ForegroundColor Cyan
Write-Host "  - 저장소 : $RepoRoot"
Write-Host "  - 실행   : $RunnerBat --nopause"

if (-not (Test-Path $RunnerBat)) {
    Write-Host ""
    Write-Host "[오류] 실행 파일을 찾을 수 없습니다: $RunnerBat" -ForegroundColor Red
    Write-Host "       stock_analyzer 저장소를 최신으로 받은 뒤(git pull) 이 파일을 다시 실행하세요."
    Write-Host ""
    exit 1
}

# cmd.exe 에 넘길 명령줄:  /c ""C:\...\run_local_all.bat" --nopause"
#  - 바깥 따옴표 한 겹은 경로에 공백이 있어도 cmd.exe 가 경로를 잘라 먹지 않게 하는 표준 방식입니다.
#    (cmd 는 양 끝 따옴표를 한 겹 벗긴 뒤  "경로" --nopause  를 실행합니다)
$TaskArgument = '/c ""{0}" --nopause"' -f $RunnerBat

Write-Host ""
Write-Host "[2/3] 작업 등록" -ForegroundColor Cyan

$ActionParams = @{
    Execute          = "cmd.exe"
    Argument         = $TaskArgument
    WorkingDirectory = $RepoRoot
}

$TriggerParams = @{
    Weekly     = $true
    DaysOfWeek = "Saturday"
    At         = "07:00"
}

# 한 주(월~금)치 60~80건 이상을 뉴스 포함/제외 두 번 연속으로 돌리므로 넉넉히 10시간
$SettingsParams = @{
    StartWhenAvailable         = $true
    AllowStartIfOnBatteries    = $true
    DontStopIfGoingOnBatteries = $true
    ExecutionTimeLimit         = (New-TimeSpan -Hours 10)
}

$RegisterParams = @{
    TaskName    = $TaskName
    Action      = (New-ScheduledTaskAction @ActionParams)
    Trigger     = (New-ScheduledTaskTrigger @TriggerParams)
    Settings    = (New-ScheduledTaskSettingsSet @SettingsParams)
    Description = "매주 토요일 07:00 run_local_all.bat --nopause 실행: git pull + 한 주치 로컬 LLM 재주입(뉴스 포함/제외) + GitHub 푸시 (놓치면 PC 켤 때 실행, 제한 10시간)"
    Force       = $true
}

Register-ScheduledTask @RegisterParams | Out-Null

# 실행 환경 참고 점검 (등록은 위에서 이미 끝났습니다)
$PyCmd = Get-Command python -ErrorAction SilentlyContinue
if (-not $PyCmd) { $PyCmd = Get-Command py -ErrorAction SilentlyContinue }

Write-Host ""
Write-Host "[3/3] 완료 - '$TaskName' 작업이 등록되었습니다!" -ForegroundColor Green
Write-Host "  - 실행 파일 : $RunnerBat"
Write-Host "  - 실행 명령 : cmd.exe $TaskArgument"
Write-Host "  - 작업 폴더 : $RepoRoot"
Write-Host "  - 실행 내용 : git pull --rebase -> 뉴스 포함 재주입 -> 뉴스 제외 재주입 -> git push"
Write-Host "  - 실행 조건 : 매주 토요일 07:00 (놓치면 PC 를 켤 때 자동 실행)"
Write-Host "  - 제한 시간 : 10시간"
if ($PyCmd) {
    Write-Host "  - Python    : $($PyCmd.Source)"
} else {
    Write-Host "  - Python    : [경고] python / py 를 찾지 못했습니다. run_local_all.bat 이 'Python was not found' 로 멈춥니다." -ForegroundColor Yellow
}
Write-Host ""
Write-Host "  ※ 기존 '$TaskName' 작업이 있으면 이 설정으로 덮어씁니다 (-Force)."
Write-Host "  ※ 지금 바로 한 번 시험 실행 : Start-ScheduledTask -TaskName $TaskName"
Write-Host "  ※ 실행 결과 확인             : Get-ScheduledTaskInfo -TaskName $TaskName"
Write-Host ""
