param(
  [string]$KList = "5,10,20,30,40,50",
  [int]$Seed = 123,
  [string]$DeviceId = $env:PHONE_AGENT_DEVICE_ID,
  [ValidateSet("prefix", "random", "stratified")]
  [string]$TaskSelect = "stratified",
  [int]$MaxSteps = 20,
  [double]$Delay = 1.0,
  [switch]$DryRun
)

$ErrorActionPreference = "Continue"

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$python = "python"
$runner = Join-Path $repoRoot "scripts/batch_harmony_app_tester_KTask.py"

$kValues = @()
foreach ($s in ($KList -split "[,\\s]+")) {
  if (-not $s) { continue }
  $v = [int]$s
  if ($v -lt 1 -or $v -gt 50) {
    throw "Invalid K value: $v (expected 1..50). Input: $KList"
  }
  $kValues += $v
}
if ($kValues.Count -le 0) {
  throw "Empty -KList. Example: -KList '5,10,20,30,40,50'"
}

$timestamp = Get-Date -Format "yyyyMMdd_HHmmss"
$outDir = Join-Path $repoRoot "docs/deploy/batch_app_test/ktask_experiment_$timestamp"
New-Item -ItemType Directory -Force -Path $outDir | Out-Null

$summary = @()
$summary += "# KTask Experiment Summary"
$summary += ""
$summary += "- started_at: $(Get-Date -Format o)"
$summary += "- device_id: $DeviceId"
$summary += "- seed: $Seed"
$summary += "- task_select: $TaskSelect"
$summary += "- max_steps: $MaxSteps"
$summary += "- delay_s: $Delay"
$summary += "- k_list: $KList"
$summary += "- dry_run: $([bool]$DryRun)"
$summary += ""
$summary += "| K | exit_code | batch_id | log | report | tasks_plan | taskbank_report |"
$summary += "|---:|---:|---|---|---|---|---|"

foreach ($k in $kValues) {
  $runnerArgs = @(
    $runner,
    "--mode", "task",
    "--apps-scope", "important",
    "--tasks-per-app", "$k",
    "--task-select", "$TaskSelect",
    "--seed", "$Seed",
    "--max-steps", "$MaxSteps",
    "--delay", "$Delay"
  )
  if ($DeviceId) {
    $runnerArgs += @("--device-id", "$DeviceId")
  }
  if ($DryRun) {
    $runnerArgs += "--dry-run"
  }

  $logPath = Join-Path $outDir "run_k$k.log"
  Write-Host ("[run] K=" + $k + " cmd=" + $python + " " + ($runnerArgs -join " "))
  & $python @runnerArgs 2>&1 | Tee-Object -FilePath $logPath
  $exitCode = $LASTEXITCODE

  $batchId = $null
  $m = Select-String -Path $logPath -Pattern "batch_id=([0-9_]+)" | Select-Object -First 1
  if ($m -and $m.Matches.Count -gt 0) {
    $batchId = $m.Matches[0].Groups[1].Value
  }
  if (-not $batchId) {
    $m2 = Select-String -Path $logPath -Pattern "report_([0-9_]+)\.md" | Select-Object -First 1
    if ($m2 -and $m2.Matches.Count -gt 0) {
      $batchId = $m2.Matches[0].Groups[1].Value
    }
  }

  $reportPath = ""
  $tasksPlanPath = ""
  $taskbankReportPath = ""
  if ($batchId) {
    $reportPath = (Join-Path $repoRoot "docs/deploy/batch_app_test/report_$batchId.md")
    $tasksPlanPath = (Join-Path $repoRoot "docs/deploy/batch_app_test/tasks-$batchId.json")
    $taskbankReportPath = (Join-Path $repoRoot "docs/deploy/batch_app_test/taskbank_report_$batchId.md")
  }

  $summary += "| $k | $exitCode | $batchId | $logPath | $reportPath | $tasksPlanPath | $taskbankReportPath |"
}

$summaryPath = Join-Path $outDir "summary.md"
$summary -join "`n" | Out-File -Encoding utf8 -FilePath $summaryPath

Write-Host "Wrote summary: $summaryPath"
