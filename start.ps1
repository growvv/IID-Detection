<#
.SYNOPSIS
One-click launcher for:
  1) HarmonyOS batch tester (HDC) and
  2) Local web viewer for docs/deploy/web_runs

Defaults are pre-filled from your latest config. Override via parameters or env vars.

Examples:
  # Start both (default)
  .\start.ps1

  # Start only web
  .\start.ps1 -NoBatch

  # Start only batch
  .\start.ps1 -NoWeb

  # Restart (stop existing viewer/tester then start again)
  .\start.ps1 -Restart

  # Override model params
  .\start.ps1 -BaseUrl http://127.0.0.1:8000/v1/ -Model autoglm-phone-9b -ApiKey xxx
#>

[CmdletBinding()]
param(
  [string]$BaseUrl = $(if ($env:PHONE_AGENT_BASE_URL) { $env:PHONE_AGENT_BASE_URL } else { "http://211.71.15.50:8100/v1/" }),
  [string]$Model = $(if ($env:PHONE_AGENT_MODEL) { $env:PHONE_AGENT_MODEL } else { "autoglm-phone-9b" }),
  [string]$ApiKey = $(if ($env:PHONE_AGENT_API_KEY) { $env:PHONE_AGENT_API_KEY } else { "qwe123xxsdsdf" }),
  [ValidateSet("hdc", "adb")]
  [string]$DeviceType = $(if ($env:PHONE_AGENT_DEVICE_TYPE) { $env:PHONE_AGENT_DEVICE_TYPE } else { "hdc" }),
  [string]$RunsRoot = "docs\deploy\web_runs",
  [int]$WebPort = 7862,
  [double]$Delays = 2.0,
  [int]$TasksPerApp = 10,
  [int]$MaxSteps = 20,
  [bool]$ShuffleTasks = $true,
  [switch]$NoBatch,
  [switch]$NoWeb,
  [switch]$OpenBrowser,
  [switch]$Restart
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

function Get-RepoRoot {
  return (Resolve-Path -LiteralPath $PSScriptRoot).Path
}

function Get-RunningPythonByScript([string]$scriptBasename) {
  $procs = Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object {
    $_.CommandLine -and ($_.CommandLine -match [regex]::Escape($scriptBasename))
  }
  return $procs
}

function Stop-RunningPythonByScript([string]$scriptBasename) {
  $procs = Get-RunningPythonByScript $scriptBasename
  foreach ($p in $procs) {
    try {
      Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
    } catch {}
  }
}

$repoRoot = Get-RepoRoot
Set-Location $repoRoot

$python = Join-Path $repoRoot ".venv\Scripts\python.exe"
if (!(Test-Path -LiteralPath $python)) {
  throw "Missing venv python at $python. Create it first (python -m venv .venv; pip install -r requirements.txt; pip install -e .)."
}

# Apply config to child processes.
$env:PHONE_AGENT_BASE_URL = $BaseUrl
$env:PHONE_AGENT_MODEL = $Model
$env:PHONE_AGENT_API_KEY = $ApiKey
$env:PHONE_AGENT_DEVICE_TYPE = $DeviceType

$ts = Get-Date -Format "yyyyMMdd_HHmmss"
$deployDir = Join-Path $repoRoot "docs\deploy"
$batchDir = Join-Path $deployDir "batch_app_test"
New-Item -ItemType Directory -Force -Path $deployDir | Out-Null
New-Item -ItemType Directory -Force -Path $batchDir | Out-Null

if ($Restart) {
  if (-not $NoBatch) { Stop-RunningPythonByScript "batch_harmony_app_tester.py" }
  if (-not $NoWeb) { Stop-RunningPythonByScript "web_runs_viewer.py" }
}

if (-not $NoBatch) {
  $existing = Get-RunningPythonByScript "batch_harmony_app_tester.py"
  if ($existing -and -not $Restart) {
    Write-Host "[batch] already running: $($existing.ProcessId -join ', ')" -ForegroundColor Yellow
  } else {
    $batchOut = Join-Path $batchDir "batch_$ts.out.log"
    $batchErr = Join-Path $batchDir "batch_$ts.err.log"

    $batchArgs = @(
      "scripts\batch_harmony_app_tester.py",
      "--delays", "$Delays",
      "--tasks-per-app", "$TasksPerApp",
      "--max-steps", "$MaxSteps"
    )
    if ($ShuffleTasks) { $batchArgs += "--shuffle-tasks" }

    $p = Start-Process -FilePath $python -ArgumentList $batchArgs -WorkingDirectory $repoRoot -RedirectStandardOutput $batchOut -RedirectStandardError $batchErr -PassThru
    Set-Content -LiteralPath (Join-Path $batchDir "batch.pid") -Value $p.Id -Encoding ASCII
    Write-Host "[batch] started pid=$($p.Id)" -ForegroundColor Green
    Write-Host "[batch] stdout=$batchOut"
    Write-Host "[batch] stderr=$batchErr"
  }
}

if (-not $NoWeb) {
  $existing = Get-RunningPythonByScript "web_runs_viewer.py"
  if ($existing -and -not $Restart) {
    Write-Host "[web] already running: $($existing.ProcessId -join ', ')" -ForegroundColor Yellow
  } else {
    $webOut = Join-Path $deployDir "web_viewer_$ts.out.log"
    $webErr = Join-Path $deployDir "web_viewer_$ts.err.log"

    $webArgs = @(
      "scripts\web_runs_viewer.py",
      "--runs-root", "$RunsRoot",
      "--host", "0.0.0.0",
      "--port", "$WebPort"
    )

    $p = Start-Process -FilePath $python -ArgumentList $webArgs -WorkingDirectory $repoRoot -RedirectStandardOutput $webOut -RedirectStandardError $webErr -PassThru
    Set-Content -LiteralPath (Join-Path $deployDir "web_viewer.pid") -Value $p.Id -Encoding ASCII
    Write-Host "[web] started pid=$($p.Id)" -ForegroundColor Green
    Write-Host "[web] url=http://127.0.0.1:$WebPort/"
    Write-Host "[web] stdout=$webOut"
    Write-Host "[web] stderr=$webErr"
  }
}

if ($OpenBrowser -and -not $NoWeb) {
  Start-Process "http://127.0.0.1:$WebPort/"
}

