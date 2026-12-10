# Inscrit (ou remplace) la tâche planifiée Windows de la factory TrampoVision : tools/factory/nuit.ps1 chaque nuit, pour
# l'utilisateur courant, sans droits d'administrateur (tâche active quand il est connecté, comme le serveur l'est toujours).
#
#   pwsh tools/factory/installer.ps1 -Config <config.json> [-Heure 01:00] [-TaskName TrampoVision-factory]
#   pwsh tools/factory/installer.ps1 -Remove [-TaskName TrampoVision-factory]
param(
  [string]$Config,
  [string]$Heure = '01:00',
  [string]$TaskName = 'TrampoVision-factory',
  [switch]$Remove
)
$ErrorActionPreference = 'Stop'

if ($Remove) {
  Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
  Write-Output "tâche $TaskName retirée"
  return
}
if (-not $Config -or -not (Test-Path $Config)) { throw 'il faut -Config <config.json> (voir tools/factory/README.md)' }
$Config = (Resolve-Path $Config).Path
$pwsh = (Get-Command pwsh).Source
$script = Join-Path $PSScriptRoot 'nuit.ps1'
$action = New-ScheduledTaskAction -Execute $pwsh -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$script`" -Config `"$Config`"" `
  -WorkingDirectory (Split-Path (Split-Path $PSScriptRoot))
$trigger = New-ScheduledTaskTrigger -Daily -At $Heure
$principal = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
# 7 h au plus : la nuit s'arrête d'elle-même à la fin du créneau, ce plafond n'est qu'un filet.
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 7) `
  -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -Hidden
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Principal $principal -Settings $settings `
  -Description 'TrampoVision : factory nocturne, une expérience à la fois sur le banc (tools/factory/nuit.ps1)' -Force | Out-Null
Write-Output "tâche $TaskName inscrite : chaque jour à $Heure, pour $([Security.Principal.WindowsIdentity]::GetCurrent().Name)"
