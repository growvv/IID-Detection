<#
.SYNOPSIS
Merge two task directories by app, appending task ids.

.DESCRIPTION
Dir structure:
  <Root>\{app}\task01\
  <Root>\{app}\task02\
  ...

This script merges tasks from -SrcDir (dir2) into -DestDir (dir1).
For each app, tasks from SrcDir are appended after the max existing task id in DestDir.
Existing task folders in DestDir are not renamed.

.EXAMPLE
.\scripts\merge_task_dirs.ps1 -DestDir "docs\deploy\web_runs\runA" -SrcDir "docs\deploy\web_runs\runB" -DryRun

.EXAMPLE
.\scripts\merge_task_dirs.ps1 -DestDir "docs\deploy\web_runs\runA" -SrcDir "docs\deploy\web_runs\runB" -WhatIf

.EXAMPLE
.\scripts\merge_task_dirs.ps1 -DestDir "docs\deploy\web_runs\runA" -SrcDir "docs\deploy\web_runs\runB" -Move
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
  [Parameter(Mandatory = $true, Position = 0)]
  [string]$DestDir,

  [Parameter(Mandatory = $true, Position = 1)]
  [string]$SrcDir,

  [ValidateRange(0, 64)]
  [int]$Pad = 2,

  [switch]$Move,

  [switch]$DryRun
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

function Get-TaskInfos {
  param([Parameter(Mandatory = $true)][string]$AppDir)

  $infos = @()
  foreach ($d in (Get-ChildItem -LiteralPath $AppDir -Directory -Force)) {
    $m = [regex]::Match($d.Name, '^task(?<num>\d+)$')
    if (-not $m.Success) { continue }

    $numText = $m.Groups['num'].Value
    $infos += [pscustomobject]@{
      Dir = $d
      Name = $d.Name
      Num = [int]$numText
      Digits = $numText.Length
    }
  }

  return $infos
}

if (-not (Test-Path -LiteralPath $DestDir -PathType Container)) {
  throw "DestDir is not a folder: $DestDir"
}
if (-not (Test-Path -LiteralPath $SrcDir -PathType Container)) {
  throw "SrcDir is not a folder: $SrcDir"
}

$destRoot = (Resolve-Path -LiteralPath $DestDir).Path
$srcRoot = (Resolve-Path -LiteralPath $SrcDir).Path

$srcApps = @(Get-ChildItem -LiteralPath $srcRoot -Directory -Force)
if ($srcApps.Count -eq 0) {
  Write-Host "No app subfolders found under SrcDir: $srcRoot"
  exit 0
}

foreach ($srcApp in $srcApps) {
  $appName = $srcApp.Name
  $destAppPath = Join-Path $destRoot $appName
  if (-not (Test-Path -LiteralPath $destAppPath -PathType Container)) {
    if ($DryRun) {
      Write-Host "[app] $appName (create) $destAppPath"
    } else {
      if ($PSCmdlet.ShouldProcess($destAppPath, "Create directory")) {
        New-Item -ItemType Directory -Force -Path $destAppPath | Out-Null
      }
    }
  }

  $destTasks = @()
  if (Test-Path -LiteralPath $destAppPath -PathType Container) {
    $destTasks = @(Get-TaskInfos -AppDir $destAppPath)
  }
  $destMax = 0
  $destMaxDigits = 0
  if ($destTasks.Count -gt 0) {
    $destMax = [int](($destTasks | Measure-Object -Property Num -Maximum).Maximum)
    $destMaxDigits = [int](($destTasks | Measure-Object -Property Digits -Maximum).Maximum)
  }

  $srcTasks = @(Get-TaskInfos -AppDir $srcApp.FullName | Sort-Object Num, Name)
  if ($srcTasks.Count -eq 0) {
    continue
  }

  $newMax = $destMax + $srcTasks.Count
  $digitsWidth = [Math]::Max($Pad, [Math]::Max($destMaxDigits, ($newMax.ToString().Length)))

  Write-Host "[app] $appName dest_max=$destMax add=$($srcTasks.Count) mode=$(@{ $true='move'; $false='copy' }[[bool]$Move]) pad=$digitsWidth"

  $idx = 1
  foreach ($t in $srcTasks) {
    $newNum = $destMax + $idx
    $newName = "task" + ("{0:D$digitsWidth}" -f $newNum)
    $destTaskPath = Join-Path $destAppPath $newName

    Write-Host ("  " + $t.Name + " -> " + $newName)

    if (Test-Path -LiteralPath $destTaskPath) {
      throw "Destination task already exists: $destTaskPath"
    }

    if (-not $DryRun) {
      if ($Move) {
        if ($PSCmdlet.ShouldProcess($t.Dir.FullName, "Move to $destTaskPath")) {
          Move-Item -LiteralPath $t.Dir.FullName -Destination $destTaskPath
        }
      } else {
        if ($PSCmdlet.ShouldProcess($t.Dir.FullName, "Copy to $destTaskPath")) {
          Copy-Item -LiteralPath $t.Dir.FullName -Destination $destTaskPath -Recurse -Force
        }
      }
    }

    $idx++
  }
}

