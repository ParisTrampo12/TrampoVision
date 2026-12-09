# Registers (or replaces) the hourly Windows scheduled task that runs scripts/base-dropbox-drain.mjs for the current
# user, without administrator rights. It runs while that user is logged on, which the Dropbox client needs anyway.
# Every path is a parameter: nothing about the base is written in the repository.
#
#   pwsh scripts/base-dropbox-drain-task.ps1 -Inbox <drop folder> -Dest <local video folder> -Manifest <csv> `
#        -State <json> -Log <file> [-TaskName TrampoVision-vidage-depots] [-StableMinutes 10]
#   pwsh scripts/base-dropbox-drain-task.ps1 -Remove [-TaskName ...]
param(
  [string]$Inbox,
  [string]$Dest,
  [string]$Manifest,
  [string]$State,
  [string]$Log,
  [string]$TaskName = 'TrampoVision-vidage-depots',
  [int]$StableMinutes = 10,
  [switch]$Remove
)
$ErrorActionPreference = 'Stop'

if ($Remove) {
  Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
  Write-Output "task $TaskName removed"
  return
}
foreach ($name in 'Inbox', 'Dest', 'Manifest', 'State', 'Log') {
  if (-not (Get-Variable $name -ValueOnly)) { throw "missing -$name (see the header of this script)" }
}

$node = (Get-Command node).Source
$script = Join-Path $PSScriptRoot 'base-dropbox-drain.mjs'
$q = { param($s) '"' + $s + '"' }
$arguments = @(
  (& $q $script),
  '--inbox', (& $q $Inbox),
  '--dest', (& $q $Dest),
  '--manifest', (& $q $Manifest),
  '--state', (& $q $State),
  '--log', (& $q $Log),
  '--stable-minutes', $StableMinutes
) -join ' '

$action = New-ScheduledTaskAction -Execute $node -Argument $arguments -WorkingDirectory (Split-Path $PSScriptRoot)
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Hours 1)
$principal = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable `
  -ExecutionTimeLimit (New-TimeSpan -Hours 3) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -Hidden
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Principal $principal -Settings $settings `
  -Description 'TrampoVision: empties the Dropbox drop folder into the local test base (scripts/base-dropbox-drain.mjs)' `
  -Force | Out-Null
Write-Output "task $TaskName registered: every hour, as $([Security.Principal.WindowsIdentity]::GetCurrent().Name)"
