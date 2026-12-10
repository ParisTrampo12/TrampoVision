# Factory TrampoVision : une nuit d'expériences sur le banc (ParisTrampo12/TrampoVision#13). Lancée chaque nuit à 1 h par la
# tâche planifiée de tools/factory/installer.ps1, ou à la main :
#
#   pwsh tools/factory/nuit.ps1 -Config <config.json> [-Essai]
#
# Une expérience à la fois, tant qu'elle peut finir avant la fin du créneau (« fin », 7 h) : attendre qu'aucun calcul lourd ne
# tourne, mettre le commit de l'expérience dans l'arbre de travail de la factory, lancer tools/reference/banc.py contre le dernier
# retenu en mesurant la mémoire, puis factory.py décide et écrit la ligne de score dans l'issue. -Essai montre la file et l'état
# du poste sans rien lancer ni écrire sur GitHub. Créer le fichier « arret » dans le dossier des données suspend les nuits.
# Ce script tourne depuis un clone réservé à la factory, sur main ; l'expérience, elle, est mise dans un arbre de travail de ce
# clone (« arbre »). Tous les chemins sont dans la configuration, hors du dépôt (tools/factory/README.md).
param(
  [Parameter(Mandatory)][string]$Config,
  [switch]$Essai
)
$ErrorActionPreference = 'Stop'
# En tâche planifiée, la console est en page de code OEM : la sortie UTF-8 de python serait mal lue.
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$C = Get-Content $Config -Raw -Encoding utf8 | ConvertFrom-Json
$Donnees = $C.donnees
New-Item -ItemType Directory -Force $Donnees | Out-Null
$Journal = Join-Path $Donnees 'nuit.log'
$Py = $C.python
$Factory = Join-Path $PSScriptRoot 'factory.py'
$Clone = Split-Path (Split-Path $PSScriptRoot)
$Arbre = $C.arbre ?? (Join-Path $Clone '.claude\worktrees\experience')
$Nuit = Get-Date -Format 'yyyy-MM-dd'
$DebutNuit = Get-Date -Format 'yyyy-MM-ddTHH:mm:sszzz'
$Fin = [datetime]::ParseExact("$Nuit $($C.fin ?? '07:00')", 'yyyy-MM-dd HH:mm', $null)
if ($Fin -lt (Get-Date)) { $Fin = $Fin.AddDays(1) }
$ChargeMax = [int]($C.charge_max ?? 40)
# Les calculs lourds connus du serveur ; la charge du processeur attrape les autres (la factory photo tourne dans WSL).
$Motif = $C.motif_occupe ?? 'reference\.py|base-eval|banc\.py|pose-eval|precompute-samples|sports2d|photocull\.v2|-Mode entrainement'

function Note($m) {
  $ligne = "$(Get-Date -Format s) $m"
  $ligne | Add-Content -Encoding utf8 $Journal
  # Write-Host, pas Write-Output : une fonction qui note ne doit pas renvoyer la ligne avec sa valeur.
  Write-Host $ligne
}
function Factory {
  $sortie = & $Py -X utf8 $Factory @args --config $Config 2>&1
  if ($LASTEXITCODE) { throw "factory.py $($args[0]) : $sortie" }
  $sortie
}
function Charge {
  # Moyenne de trois relevés à 10 s d'écart : un pic isolé ne compte pas.
  $r = 1..3 | ForEach-Object { (Get-CimInstance Win32_Processor | Measure-Object LoadPercentage -Average).Average; Start-Sleep 10 }
  [int](($r | Measure-Object -Average).Average)
}
function Occupe {
  $p = Get-CimInstance Win32_Process | Where-Object { $_.ProcessId -ne $PID -and $_.CommandLine -match $Motif }
  if ($p) { return "calcul en cours : $(($p | ForEach-Object Name | Select-Object -Unique) -join ', ')" }
  $charge = Charge
  if ($charge -gt $ChargeMax) { return "processeur à $charge %" }
  $null
}
function Attendre([datetime]$Limite) {
  # Deux constats libres à 2 min d'écart : un calcul enchaîné juste après n'est pas pris pour un poste libre.
  $dit = $false
  while ((Get-Date) -lt $Limite) {
    $raison = Occupe
    if (-not $raison) {
      Start-Sleep -Seconds 120
      $raison = Occupe
      if (-not $raison) { return $true }
    }
    if (-not $dit) { Note "attente : $raison"; $dit = $true }
    Start-Sleep -Seconds 300
  }
  $false
}
function MemoireUtiliseeGo {
  $os = Get-CimInstance Win32_OperatingSystem
  ($os.TotalVisibleMemorySize - $os.FreePhysicalMemory) / 1MB
}
function Durees {
  $f = Join-Path $Donnees 'durees.json'
  if (Test-Path $f) { @((Get-Content $f -Raw | ConvertFrom-Json)) } else { @() }
}
function Duree {
  # La durée prévue d'une expérience : la médiane des cinq derniers bancs réussis, au moins celle de la configuration.
  # Un banc coupé n'y entre pas : il ne doit pas fermer la porte aux nuits suivantes.
  $d = @(Durees | Select-Object -Last 5 | Sort-Object)
  $mediane = if ($d.Count) { [int]$d[[int][math]::Floor(($d.Count - 1) / 2)] } else { 0 }
  [math]::Max([int]($C.duree_min ?? 150), $mediane)
}
function PreparerArbre([string]$Commit) {
  $arbre = $Arbre
  if (-not (Test-Path (Join-Path $arbre '.git'))) {
    git -C $Clone worktree prune  # un arbre supprimé à la main mais encore inscrit bloquerait l'ajout
    git -C $Clone worktree add --detach $arbre | Out-Null
    if ($LASTEXITCODE) { throw "git worktree add $arbre" }
  }
  git -C $arbre fetch --quiet origin
  git -C $arbre checkout --quiet --detach --force $Commit
  if ($LASTEXITCODE) { throw "git checkout $Commit" }
  git -C $arbre clean -fdq  # sans -x : node_modules et les modèles téléchargés restent
  $empreinte = (Get-FileHash (Join-Path $arbre 'package-lock.json')).Hash
  $f = Join-Path $Donnees 'package-lock.hash'
  if (-not (Test-Path (Join-Path $arbre 'node_modules')) -or -not (Test-Path $f) -or (Get-Content $f) -ne $empreinte) {
    Note "npm ci dans l'arbre de la factory"
    # npm ci vide node_modules d'abord : sans empreinte, un échec à mi-chemin est refait au passage suivant.
    Remove-Item $f -ErrorAction SilentlyContinue
    Push-Location $arbre
    try {
      npm ci *>> $Journal
      if ($LASTEXITCODE) { throw 'npm ci' }
      npm i --no-save playwright-core *>> $Journal
      if ($LASTEXITCODE) { throw 'npm i playwright-core' }
    } finally { Pop-Location }
    $empreinte | Set-Content $f
  }
  $arbre
}
function Banc($Exp, [string]$Sortie, [datetime]$Limite) {
  # Le banc contre le dernier retenu. Renvoie la mémoire prise en plus au plus (Go, relevée chaque minute) et, si le banc a
  # été arrêté à la limite, la cause : elle tient au créneau, pas au code de l'expérience.
  $champ = Join-Path $Donnees 'champion.json'
  $contre = if (Test-Path $champ) { (Get-Content $champ -Raw -Encoding utf8 | ConvertFrom-Json).score_json } else { $C.champion_initial }
  # Le juge est celui de ce dépôt (main, à jour) ; seule l'appli analysée vient de l'expérience (--racine).
  $argsBanc = @('-X', 'utf8', (Join-Path $PSScriptRoot '..\reference\banc.py'), '--jeu', $C.jeu, '--sortie', $Sortie, '--moteur', $Exp.moteur, '--racine', $Arbre)
  $argsBanc += @('--relecture', $(if ($Exp.relecture) { 'on' } else { 'off' }))  # explicite : le défaut de l'appli peut changer
  if ($contre) { $argsBanc += @('--contre', $contre) }
  New-Item -ItemType Directory -Force $Sortie | Out-Null
  $base = MemoireUtiliseeGo
  $max = 0
  $coupe = $null
  $p = Start-Process -FilePath $Py -ArgumentList ($argsBanc | ForEach-Object { if ($_ -match '\s') { "`"$_`"" } else { $_ } }) `
    -WorkingDirectory $PSScriptRoot -RedirectStandardOutput "$Sortie.log" -RedirectStandardError "$Sortie.err" -NoNewWindow -PassThru
  while (-not $p.WaitForExit(60000)) {
    $max = [math]::Max($max, (MemoireUtiliseeGo) - $base)
    if ((Get-Date) -gt $Limite) {
      Note "banc arrêté : créneau dépassé"
      taskkill /T /F /PID $p.Id *> $null
      $coupe = "banc arrêté à $($Limite.ToString('HH:mm')), créneau dépassé"
      break
    }
  }
  @{ memoire = [math]::Round($max, 1); coupe = $coupe }
}

# --- la nuit -------------------------------------------------------------------------------------------------------------

function Publier {
  # Le suivi au format photo-factory, dans le dépôt privé de la config (« publication », #20) : un échec (réseau) ne coûte pas
  # la nuit, le passage suivant republie tout.
  try { Factory publier @args | Out-Null } catch { Note "suivi non publié : $_" }
}

if (Test-Path (Join-Path $Donnees 'arret')) {
  Note 'factory suspendue (fichier arret)'
  if (-not $Essai) { Publier --bilan 'factory suspendue' }
  return
}
# Les outils de la factory suivent main : nuit.ps1 changé sert la nuit suivante, factory.py et banc.py tout de suite.
if (-not $Essai) { git -C $Clone pull --quiet --ff-only *>> $Journal }
Note "nuit du $Nuit : début (fin du créneau $($Fin.ToString('HH:mm')), essai : $([bool]$Essai))"
if ($Essai) {
  Note "file : $(Factory file)"
  Note "poste : $(Occupe ?? 'libre') ; mémoire utilisée $([math]::Round((MemoireUtiliseeGo), 1)) Go"
  try { Note "suivi : $(Factory publier --sans-pousser)" } catch { Note "suivi : $_" }
  return
}
try { Factory rapport | Out-Null } catch { Note "rapport en retard : $_" }
$passees = @()
$attente = @()
while ($true) {
  try { $suivante = (Factory file) | ConvertFrom-Json } catch { Note "file illisible : $_"; break }
  $attente = @($suivante.attente)
  if (-not $suivante.issue) { Note 'plus d''expérience prête'; break }
  $duree = Duree
  if ((Get-Date).AddMinutes($duree) -gt $Fin) { Note "#$($suivante.issue) attendra : $duree min ne tiennent plus avant $($Fin.ToString('HH:mm'))"; break }
  if (-not (Attendre $Fin.AddMinutes(-$duree))) { Note "#$($suivante.issue) attendra : le poste n'a pas été libre à temps"; break }
  $nom = "$Nuit`_$($suivante.issue)-$($suivante.commit.Substring(0, 7))"
  $sortie = Join-Path $Donnees $nom
  Note "#$($suivante.issue) ($($suivante.titre)) : commit $($suivante.commit.Substring(0, 7)), moteur $($suivante.moteur), relecture $($suivante.relecture)"
  $debut = Get-Date
  $memoire = $null
  $horsExp = $null
  $contient = $false
  try {
    $arbre = PreparerArbre $suivante.commit
  } catch {
    # Réseau, npm : rien n'est jugé, l'expérience repasse la nuit suivante.
    Note "#$($suivante.issue) : arbre non préparé ($_), reprise la nuit suivante"
    break
  }
  $champ = Join-Path $Donnees 'champion.json'
  if (Test-Path $champ) {
    $commitChamp = (Get-Content $champ -Raw -Encoding utf8 | ConvertFrom-Json).commit
    if ($commitChamp) { git -C $arbre merge-base --is-ancestor $commitChamp $suivante.commit; $contient = -not $LASTEXITCODE }
  }
  try { Factory debut --issue $suivante.issue | Out-Null } catch { Note "label en-cours : $_" }
  try {
    $banc = Banc $suivante $sortie $Fin.AddMinutes(30)
    $memoire = $banc.memoire
    $horsExp = $banc.coupe
  } catch {
    Note "#$($suivante.issue) : $_"
    $horsExp = "banc non lancé : $_"
  }
  $minutes = [int]((Get-Date) - $debut).TotalMinutes
  $finArgs = @('--issue', $suivante.issue, "--titre=$($suivante.titre)", '--sortie', $sortie, '--commit', $suivante.commit, '--moteur', $suivante.moteur, '--duree-min', $minutes, '--nuit', $Nuit)
  if ($suivante.relecture) { $finArgs += '--relecture' }
  if ($contient) { $finArgs += '--contient-champion' }
  if ($null -ne $memoire) { $finArgs += @('--memoire-go', $memoire) }
  if ($horsExp) { $finArgs += @('--hors-experience', $horsExp) }
  try { $decision = Factory fin @finArgs } catch { Note "#$($suivante.issue) : décision impossible ($_)"; break }
  Note "#$($suivante.issue) finie en $minutes min, mémoire +$memoire Go : $decision"
  if (Test-Path (Join-Path $sortie 'score.json')) {
    ConvertTo-Json -InputObject @(@(Durees) + $minutes | Select-Object -Last 20) | Set-Content (Join-Path $Donnees 'durees.json')
  }
  if ($C.copie) {
    New-Item -ItemType Directory -Force (Join-Path $C.copie $nom) | Out-Null
    Copy-Item (Join-Path $sortie '*') (Join-Path $C.copie $nom) -Include score.md, score.json, resultat.json -ErrorAction SilentlyContinue
  }
  # Le résumé de factory.py fin : contre le dernier retenu (le verdict) et contre la prod (le progrès réel).
  $resume = try { ([string]($decision | Select-Object -Last 1) | ConvertFrom-Json).resume } catch { $null }
  $passees += "- #$($suivante.issue) $($suivante.titre) : $($resume ?? $decision)"
  Publier --bilan "#$($suivante.issue) passée au banc"
  # Un banc sans score (poste, créneau, code) : la suite attend la nuit suivante.
  if (-not (Test-Path (Join-Path $sortie 'score.json'))) { break }
}
try { Factory rapport | Out-Null } catch { Note "rapport en retard (repris la nuit suivante) : $_" }

# Le compte rendu de la nuit, hors du dépôt : ce qui est passé au banc, ce qui attend.
$cr = @("# Factory TrampoVision, nuit du $Nuit", '', '## Passées au banc', '')
$cr += if ($passees) { $passees } else { '- aucune' }
$cr += @('', '## En attente', '')
$cr += if ($attente) { $attente | ForEach-Object { "- #$($_.issue) $($_.titre) : $($_.raison)" } } else { '- rien' }
$fichier = Join-Path $Donnees "nuit-$Nuit.md"
$cr | Set-Content -Encoding utf8 $fichier
if ($C.copie) { Copy-Item $fichier $C.copie }
Publier --nuit-debut $DebutNuit --bilan "nuit du $Nuit : $($passees.Count) passée(s) au banc, $($attente.Count) en attente"
Note "nuit du $Nuit : fin"
