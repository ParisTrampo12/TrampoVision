# Factory TrampoVision : une nuit d'expériences sur le banc (ParisTrampo12/TrampoVision#13). Lancée chaque nuit à 1 h par la
# tâche planifiée de tools/factory/installer.ps1, ou à la main :
#
#   pwsh tools/factory/nuit.ps1 -Config <config.json> [-Essai]
#
# Une expérience à la fois, tant qu'elle peut finir avant la fin du créneau (« fin », 7 h) : attendre qu'aucun calcul lourd de
# TrampoVision ne tourne et qu'il reste assez de mémoire, mettre le commit de l'expérience dans l'arbre de travail de la factory, lancer tools/reference/banc.py contre le dernier
# retenu en mesurant la mémoire, puis factory.py décide et écrit la ligne de score dans l'issue. -Essai montre la file et l'état
# du poste sans rien lancer ni écrire sur GitHub. Créer le fichier « arret » dans le dossier des données suspend les nuits.
# La factory tourne en même temps que la factory photo, en priorité basse (#22) : la charge du processeur ne l'arrête plus.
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
# Au-dessus de ce seuil, un démarrage est noté dans nuit.log avec la charge : elle ne bloque plus (#22).
$ChargeMax = [int]($C.charge_max ?? 40)
# Garde-fous de mémoire : ne pas démarrer sous memoire_libre_min_go libres, arrêter le banc sous memoire_libre_arret_go.
$MemoireMin = [double]($C.memoire_libre_min_go ?? 4)
$MemoireArret = [double]($C.memoire_libre_arret_go ?? 1.5)
# Au-delà de ce que prend le banc lui-même, un manque de mémoire est imputé à l'expérience, pas au poste.
$MemoireBanc = [double]($C.memoire_banc_max_go ?? 8)
# Priorité de la factory et de tout ce qu'elle lance (git, npm, banc, node, navigateur) : BelowNormal ou Idle.
$Priorite = [Diagnostics.ProcessPriorityClass]($C.priorite ?? 'BelowNormal')
if ($Priorite -notin 'BelowNormal', 'Idle') { throw "priorite : BelowNormal ou Idle, pas $Priorite" }
# Windows donne la priorité BelowNormal ou Idle d'un processus à ceux qu'il lance : la poser ici couvre toute la nuit.
[Diagnostics.Process]::GetCurrentProcess().PriorityClass = $Priorite
# Les calculs lourds connus de TrampoVision et du poste (la factory photo, elle, n'empêche plus de démarrer).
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
  # La charge du processeur sur 30 s, en temps réel (GetSystemTimes, voir TempsPoste) : un pic isolé ne compte pas.
  # Pas Win32_Processor.LoadPercentage : sur le serveur, il affiche 70-90 % quand le temps processeur réel est de 15-25 %.
  $a = TempsPoste
  Start-Sleep 30
  $b = TempsPoste
  $total = $b.total - $a.total
  if ($total -le 0) { return 0 }
  [int](100 * ($b.occupe - $a.occupe) / $total)
}
function MemoireLibreGo {
  (Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory / 1MB
}
function Occupe {
  # Un calcul lourd connu, ou trop peu de mémoire libre. La charge du processeur n'en fait plus partie (#22).
  $p = Get-CimInstance Win32_Process | Where-Object { $_.ProcessId -ne $PID -and $_.CommandLine -match $Motif }
  if ($p) { return "calcul en cours : $(($p | ForEach-Object Name | Select-Object -Unique) -join ', ')" }
  $libre = MemoireLibreGo
  if ($libre -lt $MemoireMin) { return "mémoire libre $([math]::Round($libre, 1)) Go, sous $MemoireMin Go" }
  $null
}
function Gourmands([string]$Pourquoi) {
  # Pour trouver la cause d'une charge haute (#22) : les 5 processus Windows les plus gourmands en processeur (compteurs de
  # performance, qui voient aussi vmmemWSL) et, si WSL en fait partie, le haut de « top » de chaque distribution active.
  # Rien ne sort du poste : nuit.log est hors du dépôt.
  try {
    $n = [Environment]::ProcessorCount
    $top = @(Get-CimInstance Win32_PerfFormattedData_PerfProc_Process | Where-Object { $_.Name -notin '_Total', 'Idle' } |
        Sort-Object PercentProcessorTime -Descending | Select-Object -First 5)
    Note "$Pourquoi ; les plus gourmands : $(($top | ForEach-Object { '{0} {1:N0} %' -f $_.Name, ($_.PercentProcessorTime / $n) }) -join ', ')"
    if ($top.Name -match '^vmmem') {
      foreach ($d in @((wsl.exe -l --running -q) -replace "`0", '' | ForEach-Object Trim | Where-Object { $_ })) {
        # Une distribution qui ne répond pas ne doit pas retenir la nuit : 15 s au plus.
        $j = Start-Job { param($d) wsl.exe -d $d -e top -b -n 1 2>&1 | Select-Object -First 12 } -ArgumentList $d
        $l = if (Wait-Job $j -Timeout 15) { Receive-Job $j } else { Stop-Job $j; 'pas de réponse en 15 s' }
        Remove-Job $j -Force
        $l = $l | ForEach-Object { ([string]$_).Trim() } | Where-Object { $_ } | ForEach-Object { $_.Substring(0, [math]::Min(120, $_.Length)) }
        Note "WSL $d : $($l -join ' | ')"
      }
    }
  } catch { Note "relevé des processus gourmands manqué : $_" }
}
function Descendants([int]$Racine) {
  # Les processus lancés par $Racine, de proche en proche. Un enfant doit être né après son parent : Windows garde le PID d'un
  # parent mort depuis longtemps, et ce PID peut avoir été repris (sans ce contrôle, explorer passerait pour un enfant du banc).
  $tous = @(Get-CimInstance Win32_Process -Property ProcessId, ParentProcessId, CreationDate)
  $nes = @{}
  foreach ($e in $tous) { $nes[[int]$e.ProcessId] = $e.CreationDate }
  $ids = [Collections.Generic.HashSet[int]]::new()
  $file = [Collections.Generic.Queue[int]]::new()
  $file.Enqueue($Racine)
  while ($file.Count) {
    $id = $file.Dequeue()
    $neParent = $nes[$id]
    if (-not $neParent) { continue }
    foreach ($e in $tous) {
      if ($e.ParentProcessId -eq $id -and $e.CreationDate -ge $neParent -and $ids.Add([int]$e.ProcessId)) { $file.Enqueue([int]$e.ProcessId) }
    }
  }
  @($ids)
}
function Abaisser([int[]]$Ids) {
  # Filet : un processus qui aurait repris une priorité normale (un navigateur peut la régler lui-même) est remis en bas.
  foreach ($id in $Ids) {
    try {
      $pr = Get-Process -Id $id -ErrorAction Stop
      if ($pr.PriorityClass -notin 'BelowNormal', 'Idle') { $pr.PriorityClass = $Priorite }
    } catch {}  # fini entre-temps, ou refusé : sans gravité
  }
}
function MemoireArbreGo([int[]]$Ids) {
  # La mémoire du banc lui-même (python, node, navigateur), pas celle du poste : la factory photo tourne à côté (#22).
  $total = 0
  foreach ($id in $Ids) { try { $total += (Get-Process -Id $id -ErrorAction Stop).WorkingSet64 } catch {} }
  $total / 1GB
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
function TempsPoste {
  # Temps processeur cumulé du poste (secondes, tous cœurs) : total et occupé. GetSystemTimes voit aussi WSL (vmmemWSL), dont le
  # temps n'est pas lisible processus par processus.
  if (-not ('Factory.Temps' -as [type])) {
    Add-Type -Namespace Factory -Name Temps -MemberDefinition '[DllImport("kernel32.dll")] public static extern bool GetSystemTimes(out long idle, out long kernel, out long user);'
  }
  $idle = 0L; $noyau = 0L; $user = 0L
  [void][Factory.Temps]::GetSystemTimes([ref]$idle, [ref]$noyau, [ref]$user)
  # Le temps noyau comprend le temps inoccupé.
  @{ total = ($noyau + $user) / 1e7; occupe = ($noyau + $user - $idle) / 1e7 }
}
function TempsArbre([int[]]$Ids) {
  $t = 0.0
  foreach ($id in $Ids) { try { $t += (Get-Process -Id $id -ErrorAction Stop).TotalProcessorTime.TotalSeconds } catch {} }
  $t
}
function ChargeAutre($Avant, $Apres) {
  # La part du processeur prise par le reste du poste (la factory photo comprise) entre deux relevés : occupé moins le banc.
  $total = $Apres.poste.total - $Avant.poste.total
  if ($total -le 0) { return 0 }
  $autre = ($Apres.poste.occupe - $Avant.poste.occupe) - [math]::Max(0, $Apres.banc - $Avant.banc)
  [int][math]::Max(0, [math]::Min(100, 100 * $autre / $total))
}
function Banc($Exp, [string]$Sortie, [datetime]$Limite) {
  # Le banc contre le dernier retenu. Renvoie la mémoire prise par le banc au plus (Go, somme de son arbre de processus, relevée
  # chaque minute), la plus haute part du processeur prise par le reste du poste pendant le banc et, si le banc a été arrêté, la cause : elle
  # tient au créneau ou au poste, pas au code de l'expérience (« poste » : elle ne compte pas comme essai).
  $champ = Join-Path $Donnees 'champion.json'
  $contre = if (Test-Path $champ) { (Get-Content $champ -Raw -Encoding utf8 | ConvertFrom-Json).score_json } else { $C.champion_initial }
  # Le juge est celui de ce dépôt (main, à jour) ; seule l'appli analysée vient de l'expérience (--racine).
  $argsBanc = @('-X', 'utf8', (Join-Path $PSScriptRoot '..\reference\banc.py'), '--jeu', $C.jeu, '--sortie', $Sortie, '--moteur', $Exp.moteur, '--racine', $Arbre)
  $argsBanc += @('--relecture', $(if ($Exp.relecture) { 'on' } else { 'off' }))  # explicite : le défaut de l'appli peut changer
  if ($contre) { $argsBanc += @('--contre', $contre) }
  New-Item -ItemType Directory -Force $Sortie | Out-Null
  $max = 0.0  # un double : [math]::Max(0, x) prendrait la version entière et tronquerait les Go
  $chargeHaute = 0
  $releve = $null
  $vuCharge = $null
  $coupe = $null
  $poste = $false
  $p = Start-Process -FilePath $Py -ArgumentList ($argsBanc | ForEach-Object { if ($_ -match '\s') { "`"$_`"" } else { $_ } }) `
    -WorkingDirectory $PSScriptRoot -RedirectStandardOutput "$Sortie.log" -RedirectStandardError "$Sortie.err" -NoNewWindow -PassThru
  try {
    while (-not $p.WaitForExit(60000)) {
      $libre = $null
      try {
        # Un relevé qui échoue (WMI) ne doit ni arrêter le banc ni le laisser sans surveillance : on passe à la minute suivante.
        # La mémoire d'abord : le relevé des processus gourmands plus bas peut prendre quelques secondes.
        $libre = MemoireLibreGo
        $ids = @($p.Id) + (Descendants $p.Id)
        Abaisser $ids
        $max = [math]::Max($max, (MemoireArbreGo $ids))
        # Le temps du banc se compte sur ses processus vivants : un enfant mort dans la minute ferait paraître le reste du poste
        # plus chargé (l'erreur va vers « poste », bornée par POSTE_MAX nuits côté factory.py).
        $nouveau = @{ poste = TempsPoste; banc = TempsArbre $ids }
        if ($releve) {
          $autre = ChargeAutre $releve $nouveau
          $chargeHaute = [math]::Max($chargeHaute, $autre)
          # Une fois par heure au plus : de quoi trouver la cause sans noyer le journal.
          if ($autre -gt $ChargeMax -and (-not $vuCharge -or ((Get-Date) - $vuCharge).TotalMinutes -ge 60)) {
            Gourmands "pendant le banc, le reste du poste prend $autre % du processeur"
            $vuCharge = Get-Date
          }
        }
        $releve = $nouveau
      } catch {
        Note "relevé du poste manqué : $_"  # $libre garde la mémoire relevée avant l'erreur, s'il y en a une
      }
      if ($null -ne $libre -and $libre -lt $MemoireArret) {
        # Le poste manque de mémoire : arrêter le banc plutôt que de faire tomber la factory photo. Si le banc lui-même
        # dépasse son budget, c'est l'expérience (essai compté) ; sinon, le poste.
        Note "banc arrêté : mémoire libre $([math]::Round($libre, 1)) Go, sous $MemoireArret Go (banc : $([math]::Round($max, 1)) Go)"
        $coupe = "banc arrêté, mémoire libre du poste sous $MemoireArret Go (banc : $([math]::Round($max, 1)) Go)"
        $poste = $max -lt $MemoireBanc
        break
      }
      if ((Get-Date) -gt $Limite) {
        Note "banc arrêté : créneau dépassé"
        $coupe = "banc arrêté à $($Limite.ToString('HH:mm')), créneau dépassé"
        break
      }
    }
  } finally {
    # Quoi qu'il arrive (arrêt voulu, erreur), le banc ne survit pas à cette fonction.
    if (-not $p.HasExited) { taskkill /T /F /PID $p.Id *> $null }
  }
  @{ memoire = [math]::Round($max, 1); charge = $chargeHaute; coupe = $coupe; poste = $poste }
}
function AnalyseCoupee([string]$Sortie, [int]$Charge) {
  # Plus de vidéos non analysées que le dernier retenu, quand le reste du poste chargeait le processeur : les délais de l'appli (30 min par vidéo) ont pu
  # tomber à cause de la factory photo. Pas de verdict sur cette mesure, elle repasse (#22). Sans charge haute, c'est l'expérience.
  if ($Charge -le $ChargeMax) { return $null }
  $f = Join-Path $Sortie 'score.json'
  if (-not (Test-Path $f)) { return $null }
  $champ = Join-Path $Donnees 'champion.json'
  $ref = if (Test-Path $champ) { (Get-Content $champ -Raw -Encoding utf8 | ConvertFrom-Json).score_json } else { $C.champion_initial }
  if (-not $ref -or -not (Test-Path $ref)) { return $null }
  $exp = Get-Content $f -Raw -Encoding utf8 | ConvertFrom-Json
  $avant = Get-Content $ref -Raw -Encoding utf8 | ConvertFrom-Json
  # Seulement sur le même jeu, et avec les deux comptes : sinon la comparaison ne veut rien dire (pas de verdict d'office).
  if ($exp.jeu -ne $avant.jeu) { return $null }
  foreach ($k in 'videos', 'analysees') { if ($null -eq $exp.$k -or $null -eq $avant.$k) { return $null } }
  $manque = ($exp.videos - $exp.analysees) - ($avant.videos - $avant.analysees)
  if ($manque -gt 0) { return "$manque vidéo(s) non analysée(s) de plus que le dernier retenu, reste du poste jusqu'à $Charge % du processeur" }
  $null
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
Gourmands "début de nuit, processeur à $(Charge) %"
if ($Essai) {
  Note "file : $(Factory file)"
  Note "poste : $((Occupe) ?? 'libre') ; mémoire utilisée $([math]::Round((MemoireUtiliseeGo), 1)) Go, libre $([math]::Round((MemoireLibreGo), 1)) Go ; processeur à $(Charge) % ; priorité $Priorite"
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
  $charge = Charge
  if ($charge -gt $ChargeMax) {
    Note "#$($suivante.issue) démarre malgré le processeur à $charge % (au-dessus de $ChargeMax %) : priorité $Priorite, les autres calculs gardent la main"
    Gourmands "processeur à $charge % au démarrage de #$($suivante.issue)"
  }
  $nom = "$Nuit`_$($suivante.issue)-$($suivante.commit.Substring(0, 7))"
  $sortie = Join-Path $Donnees $nom
  Note "#$($suivante.issue) ($($suivante.titre)) : commit $($suivante.commit.Substring(0, 7)), moteur $($suivante.moteur), relecture $($suivante.relecture)"
  $debut = Get-Date
  $memoire = $null
  $horsExp = $null
  $poste = $false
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
    $poste = $banc.poste
    if (-not $horsExp) {
      $horsExp = AnalyseCoupee $sortie $banc.charge
      if ($horsExp) { $poste = $true; Note "#$($suivante.issue) : $horsExp, pas de verdict" }
    }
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
  if ($poste) { $finArgs += '--poste' }
  try { $decision = Factory fin @finArgs } catch { Note "#$($suivante.issue) : décision impossible ($_)"; break }
  Note "#$($suivante.issue) finie en $minutes min, mémoire du banc $memoire Go : $decision"
  if (-not $poste -and (Test-Path (Join-Path $sortie 'score.json'))) {  # un banc gêné par le poste ne fixe pas la durée prévue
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
  # Un banc sans score (poste, créneau, code), ou gêné par le poste : la suite attend la nuit suivante (sans quoi la même
  # expérience, non rangée, repasserait tout de suite).
  if ($poste -or -not (Test-Path (Join-Path $sortie 'score.json'))) { break }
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
