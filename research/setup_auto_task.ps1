# Windows 작업 스케줄러 자동 등록 스크립트 (매일 18:00 실행 / 놓친 경우 PC 켜자마자 실행)
$ErrorActionPreference = "Stop"

$ResearchDir = $PSScriptRoot
$PythonExe = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $PythonExe) {
    $PythonExe = "C:\Python313\python.exe"
}

$TaskName = "StockAnalyzer_LocalLLM"
$Action = New-ScheduledTaskAction `
    -Execute $PythonExe `
    -Argument "run_local_replay.py --git-push" `
    -WorkingDirectory $ResearchDir

# 매일 오후 6시(18:00) 트리거
$Trigger = New-ScheduledTaskTrigger -Daily -At "18:00"

# StartWhenAvailable: 18시를 놓쳤을 때(예: 19시에 PC를 켰을 때) 즉시 실행
$Settings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Hours 3)

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $Action `
    -Trigger $Trigger `
    -Settings $Settings `
    -Description "매일 18시 이후 로컬 LLM 스냅샷 자동 재주입 및 GitHub 푸시" `
    -Force | Out-Null

Write-Host ""
Write-Host "[완료] '$TaskName' 자동 실행 작업이 등록되었습니다!" -ForegroundColor Green
Write-Host "  - 실행 경로 : $ResearchDir"
Write-Host "  - 실행 명령 : $PythonExe run_local_replay.py --git-push"
Write-Host "  - 실행 조건 : 매일 18:00 (18시 이후에 PC를 켜면 켜자마자 자동 실행)"
Write-Host ""
