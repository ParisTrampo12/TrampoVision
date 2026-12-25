# Inscrit (ou remplace) la tâche planifiée Windows de la factory TrampoVision : tools/factory/nuit.ps1 aux créneaux de la config
# (#24), pour l'utilisateur courant, sans droits d'administrateur (tâche active quand il est connecté, comme le serveur l'est
# toujours). Déclencheurs : le début de chaque créneau (lundi-vendredi), puis chaque heure jusqu'à sa fin, week-end compris, et
# l'ouverture de session : après un redémarrage, la passe suivante reprend le créneau en cours. Une seule passe à la fois
# (IgnoreNew) ; une passe dans un créneau déjà fini ou hors créneau s'arrête aussitôt (nuit.ps1).
#
#   pwsh tools/factory/installer.ps1 -Config <config.json> [-TaskName TrampoVision-factory]
#   pwsh tools/factory/installer.ps1 -Remove [-TaskName TrampoVision-factory]
#
# Le researcher (#39, tools/factory/recherche.py) a sa propre tâche, `<TaskName>-recherche`, inscrite seulement si la config a
# « recherche.actif » à vrai (retirée sinon) : chaque heure, tous les jours, elle regarde si une passe de recherche est due.
# Avant de l'inscrire, le contrôle d'envoi (pre-push, #60) est posé dans les crochets du clone : branches factory/* seulement.
param(
  [string]$Config,
  [string]$TaskName = 'TrampoVision-factory',
  [switch]$Remove
)
$ErrorActionPreference = 'Stop'
$TaskRecherche = "$TaskName-recherche"

function Retirer([string]$Nom) {
  if (Get-ScheduledTask -TaskName $Nom -ErrorAction SilentlyContinue) {
    Unregister-ScheduledTask -TaskName $Nom -Confirm:$false
    Write-Output "tâche $Nom retirée"
  }
}

if ($Remove) {
  Retirer $TaskName
  Retirer $TaskRecherche
  return
}
if (-not $Config -or -not (Test-Path $Config)) { throw 'il faut -Config <config.json> (voir tools/factory/README.md)' }
$Config = (Resolve-Path $Config).Path
$pwsh = (Get-Command pwsh).Source
$script = Join-Path $PSScriptRoot 'nuit.ps1'
$action = New-ScheduledTaskAction -Execute $pwsh -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$script`" -Config `"$Config`"" `
  -WorkingDirectory (Split-Path (Split-Path $PSScriptRoot))
$c = Get-Content $Config -Raw -Encoding utf8 | ConvertFrom-Json
$debut = $c.creneaux.debut ?? '18:00'
$fin = $c.creneaux.fin ?? '08:00'
$weekEnd = $c.creneaux.week_end_continu ?? $true
# Même lecture que factory.py (reglage_creneaux) : la fin est le lendemain matin.
$nuit = [timespan]::FromDays(1) + [timespan]$fin - [timespan]$debut
if ($nuit -le [timespan]::Zero -or $nuit -gt [timespan]::FromDays(1)) { throw "creneaux : fin $fin le lendemain de $debut" }
function Horaire($Trigger, [timespan]$Pendant) {
  # Répéter le déclencheur chaque heure pendant $Pendant : une passe arrêtée (redémarrage, erreur) est relancée dans l'heure.
  $Trigger.Repetition = (New-ScheduledTaskTrigger -Once -At 00:00 -RepetitionInterval (New-TimeSpan -Hours 1) -RepetitionDuration $Pendant).Repetition
  # Sans arrêt à la fin de la répétition : sinon le planificateur tue la passe en cours (0x41306), comme le samedi 12/12
  # au matin quand la répétition du vendredi s'est close (#13). La passe s'arrête d'elle-même à la fin du créneau.
  $Trigger.Repetition.StopAtDurationEnd = $false
  $Trigger
}
$jours = 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday'  # un créneau commence chaque jour ouvré
$trigger = @(Horaire (New-ScheduledTaskTrigger -Weekly -DaysOfWeek $jours -At $debut) ($nuit - (New-TimeSpan -Minutes 1)))
# Le week-end : samedi 0 h, chaque heure jusqu'au lundi à la fin du créneau (le créneau du vendredi court jusque-là).
if ($weekEnd) { $trigger += Horaire (New-ScheduledTaskTrigger -Weekly -DaysOfWeek Saturday -At 00:00) ([timespan]::FromDays(2) + [timespan]$fin) }
$trigger += New-ScheduledTaskTrigger -AtLogOn -User ([Security.Principal.WindowsIdentity]::GetCurrent().Name)
$principal = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
# 3 jours au plus : une passe s'arrête d'elle-même à la fin du créneau (62 h le week-end), ce plafond n'est qu'un filet.
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Days 3) `
  -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -Hidden
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Principal $principal -Settings $settings `
  -Description "TrampoVision : factory, une expérience à la fois sur le banc, en semaine $debut-$fin et le week-end en continu (tools/factory/nuit.ps1)" -Force | Out-Null
Write-Output "tâche $TaskName inscrite : créneaux du lundi au vendredi à $debut, fin à $fin le lendemain$(if ($weekEnd) { ' (vendredi : lundi)' }), pour $([Security.Principal.WindowsIdentity]::GetCurrent().Name)"

# --- le researcher (#39) : chaque heure, tous les jours ; recherche.py décide s'il faut une passe (file, plafonds, créneau).
if ($c.recherche.actif -eq $true) {
  # Le contrôle d'envoi d'abord (#60) : sans lui, pas de researcher. Un autre crochet pre-push déjà là n'est pas écrasé en silence.
  $commun = git -C $PSScriptRoot rev-parse --path-format=absolute --git-common-dir
  if ($LASTEXITCODE -or -not $commun) { throw 'contrôle d''envoi : dossier git du clone introuvable' }
  $crochet = Join-Path $commun 'hooks/pre-push'
  if ((Test-Path $crochet) -and -not (Select-String -Path $crochet -Pattern 'Contrôle d''envoi du clone de la factory' -SimpleMatch -Quiet -Encoding utf8)) {
    throw 'contrôle d''envoi : un autre crochet pre-push est déjà posé dans ce clone'
  }
  New-Item -ItemType Directory -Force (Split-Path $crochet) | Out-Null
  Copy-Item (Join-Path $PSScriptRoot 'pre-push') $crochet -Force
  Write-Output 'contrôle d''envoi posé (pre-push du clone) : branches factory/* du fork seulement'
  $python = $c.python ?? (Get-Command python).Source
  $duree = [int]($c.recherche.duree_max_min ?? 240)
  $actionR = New-ScheduledTaskAction -Execute $python `
    -Argument "`"$(Join-Path $PSScriptRoot 'recherche.py')`" passe --config `"$Config`"" -WorkingDirectory (Split-Path (Split-Path $PSScriptRoot))
  $triggerR = Horaire (New-ScheduledTaskTrigger -Daily -At 00:00) (New-TimeSpan -Hours 23 -Minutes 59)
  # Une passe à la fois (IgnoreNew, en plus du verrou de recherche.py) ; le plafond de la tâche laisse à recherche.py le temps
  # d'arrêter lui-même une passe trop longue.
  $settingsR = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes ($duree + 60)) `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -Hidden
  Register-ScheduledTask -TaskName $TaskRecherche -Action $actionR -Trigger $triggerR -Principal $principal -Settings $settingsR `
    -Description 'TrampoVision : researcher de la factory, une passe de recherche quand la file se vide (tools/factory/recherche.py)' -Force | Out-Null
  Write-Output "tâche $TaskRecherche inscrite : chaque heure, une passe de recherche si la file a besoin d'expériences"
} else {
  Retirer $TaskRecherche
}
