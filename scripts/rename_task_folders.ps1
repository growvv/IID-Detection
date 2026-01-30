<#
.SYNOPSIS
Batch rename task folders under app subfolders.

.DESCRIPTION
Given a root folder containing multiple "app" subfolders, and each app subfolder contains folders like:
  task01, task02, ...

This script renames task folders so that the smallest task index becomes -StartIndex (default mode).
Use -Sequential to renumber tasks as a contiguous sequence starting from -StartIndex.

.EXAMPLE
.\scripts\rename_task_folders.ps1 -RootDir "docs\deploy\web_runs\20260121_182347-explore" -StartIndex 11 -DryRun

.EXAMPLE
.\scripts\rename_task_folders.ps1 -RootDir "docs\deploy\web_runs\20260121_182347-explore" -StartIndex 11 -WhatIf
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
  [Parameter(Mandatory = $true, Position = 0)]
  [string]$RootDir,

  [Parameter(Mandatory = $true, Position = 1)]
  [ValidateRange(1, 2147483647)]
  [int]$StartIndex,

  [ValidateRange(0, 64)]
  [int]$Pad = 2,

  [switch]$Sequential,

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

    $numText = $m.Groups["num"].Value
    $infos += [pscustomobject]@{
      Dir = $d
      OldName = $d.Name
      OldNum = [int]$numText
      OldDigits = $numText.Length
    }
  }

  return $infos
}

if (-not (Test-Path -LiteralPath $RootDir -PathType Container)) {
  throw "RootDir is not a folder: $RootDir"
}
$rootPath = (Resolve-Path -LiteralPath $RootDir).Path

$appDirs = @(Get-ChildItem -LiteralPath $rootPath -Directory -Force)
if ($appDirs.Count -eq 0) {
  Write-Host "No app subfolders found under: $rootPath"
  exit 0
}

foreach ($app in $appDirs) {
  $taskInfos = Get-TaskInfos -AppDir $app.FullName
  if (-not $taskInfos -or $taskInfos.Count -eq 0) {
    continue
  }

  $ordered = $taskInfos | Sort-Object OldNum, OldName
  $mapping = @()

  if ($Sequential) {
    $i = 0
    foreach ($t in $ordered) {
      $mapping += [pscustomobject]@{
        OldDir = $t.Dir
        OldName = $t.OldName
        OldNum = $t.OldNum
        NewNum = $StartIndex + $i
      }
      $i++
    }
  } else {
    $minOld = [int](($ordered | Measure-Object -Property OldNum -Minimum).Minimum)
    $offset = $StartIndex - $minOld
    foreach ($t in $ordered) {
      $mapping += [pscustomobject]@{
        OldDir = $t.Dir
        OldName = $t.OldName
        OldNum = $t.OldNum
        NewNum = [int]($t.OldNum + $offset)
      }
    }
  }

  $existingMaxDigits = [int](($taskInfos | Measure-Object -Property OldDigits -Maximum).Maximum)
  $newMax = [int](($mapping | Measure-Object -Property NewNum -Maximum).Maximum)
  $digitsWidth = [Math]::Max($Pad, [Math]::Max($existingMaxDigits, ($newMax.ToString().Length)))

  foreach ($m in $mapping) {
    $m | Add-Member -NotePropertyName NewName -NotePropertyValue ("task" + ("{0:D$digitsWidth}" -f $m.NewNum))
  }

  $toRename = @($mapping | Where-Object { $_.OldName -ne $_.NewName })
  if ($toRename.Count -eq 0) {
    continue
  }

  $newNames = $mapping.NewName
  $dupes = $newNames | Group-Object | Where-Object { $_.Count -gt 1 }
  if ($dupes) {
    $d = $dupes | ForEach-Object { $_.Name } | Sort-Object
    throw "Duplicate target names in app '$($app.Name)': $($d -join ', ')"
  }

  $oldPaths = @{}
  foreach ($t in $taskInfos) {
    $oldPaths[$t.Dir.FullName] = $true
  }

  foreach ($m in $mapping) {
    $targetPath = Join-Path $app.FullName $m.NewName
    if (Test-Path -LiteralPath $targetPath) {
      $targetFull = (Resolve-Path -LiteralPath $targetPath).Path
      if (-not $oldPaths.ContainsKey($targetFull)) {
        throw "Target already exists and is not a task dir to be renamed: $targetFull"
      }
    }
  }

  Write-Host "[app] $($app.Name) tasks=$($taskInfos.Count) start=$StartIndex sequential=$([bool]$Sequential) pad=$digitsWidth"
  foreach ($c in $toRename) {
    Write-Host ("  " + $c.OldName + " -> " + $c.NewName)
  }

  if ($DryRun) {
    Write-Host "  (dry-run) skipped renaming."
    continue
  }

  $guid = [guid]::NewGuid().ToString("N")
  $tmpPrefix = "__tmp_rename_task_${guid}__"

  $tmpMappings = @()
  foreach ($m in $toRename) {
    $tmpMappings += [pscustomobject]@{
      OldPath = $m.OldDir.FullName
      TempName = ($tmpPrefix + $m.OldName)
      NewName = $m.NewName
    }
  }

  foreach ($tm in $tmpMappings) {
    if ($PSCmdlet.ShouldProcess($tm.OldPath, "Rename to $($tm.TempName)")) {
      Rename-Item -LiteralPath $tm.OldPath -NewName $tm.TempName
    }
  }

  foreach ($tm in $tmpMappings) {
    $tmpPath = Join-Path $app.FullName $tm.TempName
    if ($PSCmdlet.ShouldProcess($tmpPath, "Rename to $($tm.NewName)")) {
      Rename-Item -LiteralPath $tmpPath -NewName $tm.NewName
    }
  }
}
