# Tests de la garde de démarrage de nuit.ps1 (Occupe, Attendre) : les vraies fonctions du script, lues dans son texte, avec
# processus, mémoire, horloge et journal simulés. Rien n'est lancé ni écrit.
#
#   pwsh tools/factory/test_garde.ps1      (code de sortie 1 si un test échoue)
$ErrorActionPreference = 'Stop'
$ast = [Management.Automation.Language.Parser]::ParseFile((Join-Path $PSScriptRoot 'nuit.ps1'), [ref]$null, [ref]$null)
foreach ($nom in 'Calculs', 'Noms', 'Occupe', 'Attendre') {
  $f = $ast.Find({ param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq $nom }, $true)
  . ([scriptblock]::Create($f.Extent.Text))
}
# Les réglages du script, lus dans son texte aussi (valeurs par défaut, sans configuration).
$C = [pscustomobject]@{}
foreach ($v in 'Motif', 'MotifExclusif', 'AttenteMax') {
  $a = $ast.Find({ param($n) $n -is [Management.Automation.Language.AssignmentStatementAst] -and $n.Left.Extent.Text -eq "`$$v" }, $true)
  . ([scriptblock]::Create($a.Extent.Text))
}
$MemoireMin = 4
$Priorite = 'BelowNormal'

# Simulations.
$script:Processus = @()
$script:Libre = 10.0
$script:Horloge = [datetime]'2026-12-12T13:00:00'
$script:Notes = @()
function Get-CimInstance { $script:Processus }
function MemoireLibreGo { $script:Libre }
function Get-Date { $script:Horloge }
function Start-Sleep([int]$Seconds) { $script:Horloge = $script:Horloge.AddSeconds($Seconds) }
function Note($m) { $script:Notes += $m }
function BilanMatin {}
function P($Nom, $Ligne) { [pscustomobject]@{ ProcessId = 1000 + $script:Processus.Count; Name = $Nom; CommandLine = $Ligne } }

$echecs = 0
function Verifier([string]$Quoi, $Obtenu, $Attendu) {
  if ("$Obtenu" -ceq "$Attendu") { Write-Output "ok   $Quoi" }
  else { Write-Output "ÉCHEC $Quoi : obtenu « $Obtenu », attendu « $Attendu »"; $script:echecs++ }
}

# 1. Le cas du 12/12 : un node (et son cmd) dont un argument contient « base-eval » ne bloque plus.
$script:Processus = @(
  (P 'cmd.exe' 'cmd /c npx vite-node scripts/notation-pistes.ts --results C:\x\base-eval\2026-12-12'),
  (P 'node.exe' 'node vite-node scripts/notation-pistes.ts --results C:\x\base-eval\2026-12-12')
)
Verifier 'node et cmd « base-eval » : pas occupé' (Occupe) ''
Verifier '… mais vus comme calcul en parallèle' (Noms (Calculs $Motif)) 'cmd.exe, node.exe'
$script:Horloge = [datetime]'2026-12-12T13:00:00'
Verifier '… Attendre rend la main au premier constat' (Attendre ([datetime]'2026-12-13T07:00:00')) 'True'
Verifier '… après 2 min' ($script:Horloge.ToString('HH:mm')) '13:02'

# 2. Un autre banc (python banc.py) bloque, mais pas au-delà de attente_max_min.
$script:Processus = @((P 'python.exe' 'C:\py\python.exe -X utf8 C:\factory\tools\reference\banc.py --jeu j --sortie s'))
Verifier 'python banc.py : occupé' (Occupe).raison 'autre banc en cours : python.exe'
$script:Horloge = [datetime]'2026-12-12T13:00:00'
$script:Notes = @()
Verifier '… Attendre finit par démarrer' (Attendre ([datetime]'2026-12-13T07:00:00')) 'True'
Verifier "… pas avant $AttenteMax min" (($script:Horloge - [datetime]'2026-12-12T13:00:00').TotalMinutes -ge $AttenteMax) 'True'
Verifier '… ni bien après' (($script:Horloge - [datetime]'2026-12-12T13:00:00').TotalMinutes -lt $AttenteMax + 10) 'True'
Verifier '… et le note' ($script:Notes[-1] -like "autre banc en cours : python.exe depuis $AttenteMax min*") 'True'
$script:Processus = @((P 'python.exe' 'python -X utf8 C:\f\tools\factory\juge.py juger --config c'))
Verifier 'juge.py (#53) : occupé' ([bool](Occupe)) 'True'
$script:Processus = @((P 'python.exe' 'python "C:\Program Files\f\reference.py"'))
Verifier 'reference.py entre guillemets : occupé' ([bool](Occupe)) 'True'
$script:Processus = @((P 'python.exe' 'python C:\f\banc.py'))
Verifier 'banc.py en fin de ligne : occupé' ([bool](Occupe)) 'True'
$script:Processus = @((P 'node.exe' 'node C:\f\tools\reference\banc.py'))
Verifier 'banc.py lancé par autre chose que python : pas occupé' (Occupe) ''
$script:Processus = @((P 'python.exe' 'python C:\f\mon-banc.py.bak'))
Verifier 'autre script au nom voisin : pas occupé' (Occupe) ''

# 3. La mémoire bloque toujours, jusqu'à la limite du créneau.
$script:Processus = @()
$script:Libre = 2.5
$script:Horloge = [datetime]'2026-12-12T13:00:00'
Verifier 'mémoire basse : occupé' (Occupe).raison 'mémoire libre 2.5 Go, sous 4 Go'
Verifier '… Attendre ne démarre pas avant la limite' (Attendre ([datetime]'2026-12-12T19:00:00')) 'False'
$script:Libre = 10.0

# 4. Poste libre.
Verifier 'rien : libre' (Occupe) ''

if ($echecs) { Write-Output "$echecs échec(s)"; exit 1 }
Write-Output 'tous les tests passent'
