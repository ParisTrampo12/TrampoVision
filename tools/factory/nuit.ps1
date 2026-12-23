# Factory TrampoVision : un créneau d'expériences sur le banc (ParisTrampo12/TrampoVision#13). Lancée par la tâche planifiée
# de tools/factory/installer.ps1, ou à la main :
#
#   pwsh tools/factory/nuit.ps1 -Config <config.json> [-Essai]
#
# Les créneaux (« creneaux » de la config, #24) : en semaine de 18 h à 8 h le lendemain, et du vendredi 18 h au lundi 8 h en
# continu. Hors créneau, le script ne fait rien ; dans un créneau déjà fini, rien non plus ; dans un créneau en cours qu'aucune
# passe n'a fini (redémarrage du poste), il le reprend là où il en était (creneau.json, dans les données).
# Une expérience à la fois, tant qu'elle peut finir avant la fin du créneau : attendre qu'aucun calcul lourd de
# TrampoVision ne tourne et qu'il reste assez de mémoire, mettre le commit de l'expérience dans l'arbre de travail de la factory,
# la faire juger par tools/factory/juge.py (F1 des figures nommées, #53) en mesurant la mémoire, puis factory.py décide et écrit la ligne de score dans l'issue. File vide ou banc sans score :
# nouvel essai après une pause (« pause_min »), tant que le créneau le permet. Un compte rendu à la fin du créneau, et un bilan
# chaque matin du week-end. -Essai montre le créneau, la file et l'état du poste sans rien lancer ni écrire sur GitHub. Créer le
# fichier « arret » dans le dossier des données suspend la factory, y compris en cours de créneau (entre deux bancs).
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
# Le juge des figures nommées (#53), toujours celui de main.
$Juge = Join-Path $PSScriptRoot 'juge.py'
$Clone = Split-Path (Split-Path $PSScriptRoot)
$Arbre = $C.arbre ?? (Join-Path $Clone '.claude\worktrees\experience')
# Sans expérience prête, ou après un banc sans score, la factory réessaie au bout de cette pause, tant que le créneau le permet.
$Pause = [math]::Max(1, [int]($C.pause_min ?? 120))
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
# Les calculs lourds connus de TrampoVision et du poste : ils n'empêchent plus de démarrer, le banc tourne à côté d'eux en
# priorité basse (#22) ; ils sont notés au démarrage, et AnalyseCoupee ne juge pas un banc qu'ils ont gêné.
$Motif = $C.motif_occupe ?? 'reference\.py|base-eval|banc\.py|juge\.py|pose-eval|precompute-samples|sports2d|photocull\.v2|-Mode entrainement'
# Seul un autre banc empêche de démarrer (deux bancs fausseraient les temps des deux) : un python qui exécute juge.py, banc.py ou
# reference.py, reconnu à son exécutable et à son script, pas à un mot de sa ligne de commande (un node dont un argument
# contenait « base-eval » a bloqué la factory 17 h, le 12/12). Même lui, au-delà de attente_max_min, n'empêche plus de démarrer.
$MotifExclusif = $C.motif_exclusif ?? '[\\/ "](banc|juge|reference)\.py("|\s|$)'
$AttenteMax = [math]::Max(1, [int]($C.attente_max_min ?? 120))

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
function Calculs([string]$M, [switch]$Python) {
  # Les processus (hors cette passe) dont la ligne de commande répond à $M ; avec -Python, seulement les python.
  @(Get-CimInstance Win32_Process | Where-Object {
      $_.ProcessId -ne $PID -and $_.CommandLine -match $M -and (-not $Python -or $_.Name -match '^python')
    })
}
function Noms($Processus) { ($Processus | ForEach-Object Name | Select-Object -Unique) -join ', ' }
function Occupe {
  # Ce qui empêche de démarrer : trop peu de mémoire libre, ou un autre banc. Ni la charge du processeur (#22) ni les autres
  # calculs lourds (ils tournent à côté, en priorité normale, le banc en dessous). Rien : $null.
  $libre = MemoireLibreGo
  if ($libre -lt $MemoireMin) { return @{ raison = "mémoire libre $([math]::Round($libre, 1)) Go, sous $MemoireMin Go"; banc = $false } }
  $p = Calculs $MotifExclusif -Python
  if ($p) { return @{ raison = "autre banc en cours : $(Noms $p)"; banc = $true } }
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
  # Deux constats libres à 2 min d'écart : un banc enchaîné juste après n'est pas pris pour un poste libre. Un autre banc
  # n'est attendu que attente_max_min (un banc orphelin d'une passe arrêtée, ou figé, ne bloque pas le créneau) ; le manque de
  # mémoire, lui, toujours : le banc ferait tomber le reste du poste.
  $dit = $false
  $depuis = Get-Date
  while ((Get-Date) -lt $Limite) {
    $occ = Occupe
    if (-not $occ) {
      Start-Sleep -Seconds 120
      $occ = Occupe
      if (-not $occ) { return $true }
    }
    if ($occ.banc -and ((Get-Date) - $depuis).TotalMinutes -ge $AttenteMax) {
      Note "$($occ.raison) depuis $AttenteMax min : démarrage quand même, en priorité $Priorite"
      return $true
    }
    if (-not $dit) { Note "attente : $($occ.raison)"; $dit = $true }
    Start-Sleep -Seconds 300
    BilanMatin  # un poste occupé tout le week-end n'empêche pas les bilans du matin
  }
  $false
}
function MemoireUtiliseeGo {
  $os = Get-CimInstance Win32_OperatingSystem
  ($os.TotalVisibleMemorySize - $os.FreePhysicalMemory) / 1MB
}
function FichierDurees([string]$Etage) { Join-Path $Donnees "durees-$Etage.json" }
function Durees([string]$Etage) {
  $f = FichierDurees $Etage
  if (Test-Path $f) { @((Get-Content $f -Raw | ConvertFrom-Json)) } else { @() }
}
function Duree([string]$Etage = 'nommage') {
  # La durée prévue d'une expérience, par étage (#53) : la médiane des cinq derniers passages réussis, au moins celle de la
  # configuration (« nommage » relit des poses en cache : quelques minutes ; « amont » recalcule tout). Un passage coupé n'y
  # entre pas : il ne doit pas fermer la porte aux nuits suivantes.
  $d = @(Durees $Etage | Select-Object -Last 5 | Sort-Object)
  $mediane = if ($d.Count) { [int]$d[[int][math]::Floor(($d.Count - 1) / 2)] } else { 0 }
  $min = if ($Etage -eq 'amont') { [int]($C.duree_min ?? 150) } else { [int]($C.duree_min_nommage ?? 20) }
  [math]::Max($min, $mediane)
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
  # L'expérience jugée sur les figures nommées. Renvoie la mémoire prise par le banc au plus (Go, somme de son arbre de processus, relevée
  # chaque minute), la plus haute part du processeur prise par le reste du poste pendant le banc et, si le banc a été arrêté, la cause : elle
  # tient au créneau ou au poste, pas au code de l'expérience (« poste » : elle ne compte pas comme essai).
  # Le juge est celui de ce dépôt (main, à jour) ; seul le code qui nomme et calcule les poses vient de l'expérience (--racine).
  $argsBanc = @('-X', 'utf8', $Juge, 'juger', '--config', $Config, '--racine', $Arbre, '--sortie', $Sortie, '--etage', $Exp.etage, '--but', $Exp.but)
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
  # Plus de vidéos non analysées que le dernier retenu, quand le reste du poste chargeait le processeur : les délais du juge (30 min par vidéo) ont pu
  # tomber à cause de la factory photo. Pas de verdict sur cette mesure, elle repasse (#22). Sans charge haute, c'est l'expérience.
  if ($Charge -le $ChargeMax) { return $null }
  $f = Join-Path $Sortie 'score.json'
  if (-not (Test-Path $f)) { return $null }
  $champ = Join-Path $Donnees 'champion-figures.json'
  $ref = if (Test-Path $champ) { (Get-Content $champ -Raw -Encoding utf8 | ConvertFrom-Json).score_json }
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

# --- le créneau ---------------------------------------------------------------------------------------------------------

function Publier {
  # Le suivi au format photo-factory, dans le dépôt privé de la config (« publication », #20) : un échec (réseau) ne coûte pas
  # le créneau, le passage suivant republie tout.
  try { Factory publier @args | Out-Null } catch { Note "suivi non publié : $_" }
}
function Heure([string]$Iso) { [datetime]::ParseExact($Iso, 'yyyy-MM-ddTHH:mm:ss', $null) }
function Jour([datetime]$D) { "$($D.ToString('dddd', [Globalization.CultureInfo]'fr-FR')) $($D.ToString('HH:mm'))" }
function EcrireEtat {
  # L'état du créneau (creneau.json, hors du dépôt) : une passe relancée après un redémarrage le reprend là où il en était.
  $Etat | ConvertTo-Json -Depth 5 | Set-Content -Encoding utf8 $EtatFichier
}
function CompteRendu([string]$Quand) {
  # Le compte rendu du créneau, hors du dépôt : tout ce qui est passé au banc depuis son début (reprises comprises), ce qui attend.
  $cr = @("# Factory TrampoVision, créneau du $(Jour $DebutCreneau) au $(Jour $Fin) ($Nuit)", '', "_$Quand, $(Get-Date -Format 'yyyy-MM-dd HH:mm')_", '', '## Passées au banc', '')
  $cr += if ($Etat.passees) { $Etat.passees } else { '- aucune' }
  $cr += @('', '## En attente', '')
  $cr += if ($attente) { $attente | ForEach-Object { "- #$($_.issue) $($_.titre) : $($_.raison)" } } else { '- rien' }
  $fichier = Join-Path $Donnees "nuit-$Nuit.md"
  $cr | Set-Content -Encoding utf8 $fichier
  if ($C.copie) { try { Copy-Item $fichier $C.copie } catch { Note "compte rendu non copié : $_" } }
}
function Bilan([string]$Quand) {
  # Rapport dans les issues, compte rendu et suivi publié pour la période depuis le bilan précédent (une entrée « nuit » du
  # journal par période : la page Factory compte chaque matin du week-end).
  try { Factory rapport | Out-Null } catch { Note "rapport en retard : $_" }
  CompteRendu $Quand
  $depuis = @($Etat.passees).Count - $Etat.passees_bilan
  Publier --nuit-debut $Etat.periode --bilan "créneau du $Nuit, $($Quand.ToLower()) : $depuis passée(s) au banc depuis le dernier bilan, $($attente.Count) en attente"
  $Etat.periode = Get-Date -Format 'yyyy-MM-ddTHH:mm:sszzz'
  $Etat.passees_bilan = @($Etat.passees).Count
}
function BilanMatin {
  # Les matins intermédiaires d'un créneau de plusieurs jours (week-end) : un bilan chacun, une seule fois, même après une reprise.
  # Jamais pendant un banc (rapport et publication peuvent prendre quelques minutes, sans relevé de la mémoire) : après lui.
  if ($Essai) { return }
  $dus = @($Cr.bilans | Where-Object { (Heure $_) -le (Get-Date) -and $_ -notin $Etat.bilans })
  if (-not $dus) { return }
  try {
    $Etat.bilans = @($Etat.bilans) + $dus
    Note "bilan du matin ($(Jour (Heure $dus[-1])))"
    Bilan "Bilan du $((Heure $dus[-1]).ToString('dddd', [Globalization.CultureInfo]'fr-FR')) matin"
    EcrireEtat
  } catch { Note "bilan du matin manqué : $_" }
}
function Patienter([string]$Raison) {
  # Une pause dans le créneau avant un nouvel essai (bilans du matin compris). Faux si le créneau ne laisse plus le temps d'une
  # expérience après la pause, ou si la factory est suspendue.
  $reprise = (Get-Date).AddMinutes($Pause)
  if ($reprise.AddMinutes((Duree)) -gt $Fin) { Note "$Raison ; plus le temps d'un autre banc avant la fin du créneau"; return $false }
  if ($Raison -ne $script:DernierePause) { Note "$Raison ; nouvel essai toutes les $Pause min tant que le créneau le permet" }
  $script:DernierePause = $Raison
  while ((Get-Date) -lt $reprise) {
    Start-Sleep -Seconds ([math]::Ceiling([math]::Min(300, [math]::Max(1, ($reprise - (Get-Date)).TotalSeconds))))
    BilanMatin
    if (Test-Path (Join-Path $Donnees 'arret')) { return $false }
  }
  $true
}

# Les outils de la factory suivent main : nuit.ps1 changé sert la passe suivante, factory.py et juge.py tout de suite.
if (-not $Essai) { git -C $Clone pull --quiet --ff-only *>> $Journal }
$sortieCr = @(Factory creneau)
$sortieCr | Select-Object -SkipLast 1 | ForEach-Object { Note "$_" }  # un avertissement sur la config
$Cr = $sortieCr[-1] | ConvertFrom-Json -DateKind String
$DebutCreneau = Heure $Cr.debut
$Fin = Heure $Cr.fin
$Nuit = $DebutCreneau.ToString('yyyy-MM-dd')
$EtatFichier = Join-Path $Donnees 'creneau.json'
$Etat = if (Test-Path $EtatFichier) { Get-Content $EtatFichier -Raw -Encoding utf8 | ConvertFrom-Json -AsHashtable -DateKind String } else { @{} }
$Reprise = $Etat.debut -eq $Cr.debut
if ($Etat.debut -and -not $Reprise -and -not $Etat.fini -and -not $Essai) {
  # Un créneau précédent que sa passe n'a pas fini (arrêtée après le dernier déclencheur du créneau) : le clore avant tout, sans
  # quoi son compte rendu et son entrée de journal seraient perdus.
  $ici = $DebutCreneau, $Fin, $Nuit
  $DebutCreneau = Heure $Etat.debut
  $Fin = if ($Etat.fin) { Heure $Etat.fin } else { $DebutCreneau }
  $Nuit = $DebutCreneau.ToString('yyyy-MM-dd')
  $attente = @()
  $Etat.passees = @($Etat.passees | Where-Object { $_ })
  Note "créneau du $Nuit : clos à la passe suivante (passe arrêtée avant sa fin)"
  Bilan 'Fin du créneau (close à la passe suivante)'
  $Etat.fini = $true
  EcrireEtat
  $DebutCreneau, $Fin, $Nuit = $ici
}
if (-not $Cr.en_cours) {
  Note "hors créneau : le prochain va du $(Jour $DebutCreneau) au $(Jour $Fin) ($Nuit)"
  if (-not $Essai) { return }
} elseif ($Reprise -and $Etat.fini -and -not $Essai) {
  return  # créneau déjà fini : la tâche est relancée chaque heure du créneau, sans rien noter
}
$Suspendu = Test-Path (Join-Path $Donnees 'arret')
if ($Suspendu -and -not $Essai) {
  if (-not ($Reprise -and $Etat.suspendu)) {  # une seule note par créneau : la tâche repasse chaque heure
    Note 'factory suspendue (fichier arret)'
    Publier --bilan 'factory suspendue'
    if (-not $Reprise) { $Etat = @{ debut = $Cr.debut; fin = $Cr.fin; periode = (Get-Date -Format 'yyyy-MM-ddTHH:mm:sszzz'); passees = @(); passees_bilan = 0; bilans = @() } }
    $Etat.suspendu = $true
    EcrireEtat
  }
  return
}
if (-not $Reprise -and -not $Essai) {
  $Etat = @{ debut = $Cr.debut; fin = $Cr.fin; periode = (Get-Date -Format 'yyyy-MM-ddTHH:mm:sszzz'); passees = @(); passees_bilan = 0; bilans = @() }
}
$Etat.suspendu = $false
foreach ($k in 'passees', 'bilans') { $Etat[$k] = @($Etat[$k] | Where-Object { $_ }) }
Note "créneau du $(Jour $DebutCreneau) au $(Jour $Fin) ($Nuit) : $(if ($Essai) { 'essai' } elseif ($Reprise) { 'reprise' } else { 'début' })"
Gourmands "début de passe, processeur à $(Charge) %"
if ($Essai) {
  if ($Suspendu) { Note 'factory suspendue (fichier arret)' }
  if ($Cr.bilans) { Note "bilans du matin : $(($Cr.bilans | ForEach-Object { Jour (Heure $_) }) -join ', ')" }
  Note "file : $(Factory file)"
  $autres = Calculs $Motif
  Note "poste : $((Occupe).raison ?? 'libre')$(if ($autres) { " (en parallèle : $(Noms $autres))" }) ; mémoire utilisée $([math]::Round((MemoireUtiliseeGo), 1)) Go, libre $([math]::Round((MemoireLibreGo), 1)) Go ; processeur à $(Charge) % ; priorité $Priorite"
  try { Note "suivi : $(Factory publier --sans-pousser)" } catch { Note "suivi : $_" }
  return
}
EcrireEtat
try { Factory rapport | Out-Null } catch { Note "rapport en retard : $_" }
$attente = @()
$DernierePause = $null
while ($true) {
  BilanMatin
  if (Test-Path (Join-Path $Donnees 'arret')) { Note 'factory suspendue en cours de créneau (fichier arret)'; break }
  if ((Get-Date) -ge $Fin) { break }
  git -C $Clone pull --quiet --ff-only *>> $Journal  # factory.py et juge.py à jour, même au milieu d'un long week-end
  # Ce qui ne tient plus avant la fin laisse passer une expérience plus courte.
  $file = @('file') + @('nommage', 'amont' | Where-Object { (Get-Date).AddMinutes((Duree $_)) -gt $Fin } | ForEach-Object { '--trop-long'; $_ })
  try { $suivante = (Factory @file) | ConvertFrom-Json } catch { if (Patienter "file illisible : $_") { continue } else { break } }
  $attente = @($suivante.attente)
  if (-not $suivante.issue -and $suivante.trop_long) { Note "plus rien ne tient avant $(Jour $Fin)"; break }
  if (-not $suivante.issue) { if (Patienter ($suivante.bloque ?? 'plus d''expérience prête')) { continue } else { break } }
  $DernierePause = $null
  $duree = Duree $suivante.etage
  if (-not (Attendre $Fin.AddMinutes(-$duree))) { Note "#$($suivante.issue) attendra : le poste n'a pas été libre à temps"; Start-Sleep 1; continue }
  $autres = Calculs $Motif
  if ($autres) { Note "#$($suivante.issue) démarre en parallèle de : $(Noms $autres) (priorité $Priorite)" }
  $charge = Charge
  if ($charge -gt $ChargeMax) {
    Note "#$($suivante.issue) démarre malgré le processeur à $charge % (au-dessus de $ChargeMax %) : priorité $Priorite, les autres calculs gardent la main"
    Gourmands "processeur à $charge % au démarrage de #$($suivante.issue)"
  }
  # L'heure dans le nom : une expérience peut repasser dans le même créneau (week-end), chaque banc a son dossier.
  $nom = "$(Get-Date -Format 'yyyy-MM-dd_HHmm')`_$($suivante.issue)-$($suivante.commit.Substring(0, 7))"
  $sortie = Join-Path $Donnees $nom
  Note "#$($suivante.issue) ($($suivante.titre)) : commit $($suivante.commit.Substring(0, 7)), étage $($suivante.etage), but $($suivante.but)"
  $debut = Get-Date
  $memoire = $null
  $horsExp = $null
  $poste = $false
  $contient = $false
  try {
    $arbre = PreparerArbre $suivante.commit
  } catch {
    # Réseau, npm : rien n'est jugé, l'expérience repasse après la pause.
    if (Patienter "#$($suivante.issue) : arbre non préparé ($_)") { continue } else { break }
  }
  $champ = Join-Path $Donnees 'champion-figures.json'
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
  $finArgs = @('--issue', $suivante.issue, "--titre=$($suivante.titre)", '--sortie', $sortie, '--commit', $suivante.commit, '--branche', $suivante.branche, '--etage', $suivante.etage, '--duree-min', $minutes, '--nuit', $Nuit)
  if ($suivante.but) { $finArgs += @('--but', $suivante.but) }
  if ($contient) { $finArgs += '--contient-champion' }
  if ($null -ne $memoire) { $finArgs += @('--memoire-go', $memoire) }
  if ($horsExp) { $finArgs += @('--hors-experience', $horsExp) }
  if ($poste) { $finArgs += '--poste' }
  try { $decision = Factory fin @finArgs } catch {
    if (Patienter "#$($suivante.issue) : décision impossible ($_)") { continue } else { break }
  }
  Note "#$($suivante.issue) finie en $minutes min, mémoire du banc $memoire Go : $decision"
  if (-not $poste -and (Test-Path (Join-Path $sortie 'score.json'))) {  # un banc gêné par le poste ne fixe pas la durée prévue
    ConvertTo-Json -InputObject @(@(Durees $suivante.etage) + $minutes | Select-Object -Last 20) | Set-Content (FichierDurees $suivante.etage)
  }
  if ($C.copie) {
    New-Item -ItemType Directory -Force (Join-Path $C.copie $nom) | Out-Null
    Copy-Item (Join-Path $sortie '*') (Join-Path $C.copie $nom) -Include score.md, score.json, resultat.json -ErrorAction SilentlyContinue
  }
  # Le résumé de factory.py fin : contre le dernier retenu (le verdict) et contre la prod (le progrès réel).
  $resume = try { ([string]($decision | Select-Object -Last 1) | ConvertFrom-Json).resume } catch { $null }
  $Etat.passees = @($Etat.passees) + "- $(Jour $debut) : #$($suivante.issue) $($suivante.titre) : $($resume ?? $decision)"
  EcrireEtat
  Publier --bilan "#$($suivante.issue) passée au banc"
  # Un banc sans score (poste, créneau, code), ou gêné par le poste : la suite attend une pause (sans quoi la même expérience,
  # non rangée, repasserait tout de suite). Au deuxième banc sans score sur le même commit, factory.py la range en échec.
  if ($poste -or -not (Test-Path (Join-Path $sortie 'score.json'))) {
    if (Patienter "#$($suivante.issue) : banc sans verdict") { continue } else { break }
  }
}

# La fin du créneau : rapport dans les issues, compte rendu et suivi. Une suspension (fichier arret) n'est pas une fin : le
# créneau reprendra si le fichier est retiré avant sa fin.
$suspendu = Test-Path (Join-Path $Donnees 'arret')
Bilan $(if ($suspendu) { 'Suspendu' } else { 'Fin du créneau' })
$Etat.fini = -not $suspendu
$Etat.suspendu = $suspendu
EcrireEtat
Note "créneau du $Nuit : $(if ($suspendu) { 'suspendu' } else { 'fin' }) ($(@($Etat.passees).Count) passée(s) au banc)"
