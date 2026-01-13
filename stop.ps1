<#
.SYNOPSIS
Stop the background batch tester and/or web viewer started by start.ps1

Examples:
  .\stop.ps1
  .\stop.ps1 -OnlyWeb
  .\stop.ps1 -OnlyBatch
#>

[CmdletBinding()]
param(
  [switch]$OnlyWeb,
  [switch]$OnlyBatch
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

function Stop-ByPidFile([string]$pidFile) {
  if (!(Test-Path -LiteralPath $pidFile)) { return $false }
  $pid = (Get-Content -LiteralPath $pidFile -ErrorAction SilentlyContinue | Select-Object -First 1)
  if (-not $pid) { return $false }
  try {
    Stop-Process -Id ([int]$pid) -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $pidFile -Force -ErrorAction SilentlyContinue
    return $true
  } catch {
    return $false
  }
}

$repoRoot = (Resolve-Path -LiteralPath $PSScriptRoot).Path
$deployDir = Join-Path $repoRoot "docs\deploy"
$batchDir = Join-Path $deployDir "batch_app_test"

if (-not $OnlyBatch) {
  $ok = Stop-ByPidFile (Join-Path $deployDir "web_viewer.pid")
  if ($ok) { Write-Host "[web] stopped" -ForegroundColor Green } else { Write-Host "[web] not running (pid file missing or already stopped)" -ForegroundColor Yellow }
}

if (-not $OnlyWeb) {
  $ok = Stop-ByPidFile (Join-Path $batchDir "batch.pid")
  if ($ok) { Write-Host "[batch] stopped" -ForegroundColor Green } else { Write-Host "[batch] not running (pid file missing or already stopped)" -ForegroundColor Yellow }
}

