# Nommer les figures : ce qu'une expérience fournit à la factory

La factory (`tools/factory/juge.py`, #53) lance ces deux scripts **de la branche de l'expérience**, depuis la racine de son arbre,
et juge ce qu'ils rendent avec le code de `main`. Le contrat ne change pas dans une branche d'expérience.

## `nommer.py` : les deux étages

```
python tools/nommage/nommer.py --demande <demande.json> --sortie <predictions.json>
```

La demande donne les vidéos à nommer et, à part, de quoi apprendre (d'autres vidéos, d'autres séances) :

```json
{
  "videos": [{ "videoId": "…", "poses": "<fichier .pose.json>" }],
  "apprentissage": [
    {
      "videoId": "…",
      "poses": "<fichier .pose.json>",
      "sauts": [
        {
          "apexS": 3.2,
          "etat": "figure",
          "figure": { "quarts": 4, "sens": "back", "demi": 0, "position": "tuck", "simple": null }
        },
        { "apexS": 5.1, "etat": "rate" }
      ]
    }
  ]
}
```

La réponse donne **tous** les sauts que la chaîne voit, avec trois propositions au plus, la plus probable d'abord :

```json
{
  "videos": {
    "…": {
      "sauts": [
        {
          "apexS": 3.18,
          "propositions": [
            { "somersaults": 1, "direction": "back", "halfTwists": 0, "position": "tuck", "figure_simple": null }
          ]
        }
      ]
    }
  }
}
```

- `somersaults` en tours (par quarts), `direction` `front` ou `back`, `position` `tuck`, `pike` ou `straight` : le format des notes
  du site. `figure_simple` (`assis`, `ventre`, `dos`, `ecart`…) ne nomme la figure que si `position` est vide.
- Un saut sans proposition est un saut rendu, jamais juste. Une vidéo absente de la réponse compte comme non analysée. Une vidéo
  non demandée ou une valeur illisible fait échouer l'expérience.
- `etat` peut aussi valoir `neutre` (avis partagés) : à ne pas apprendre.
- Le script ne lit que ce que la demande lui donne : aucune autre note du poste. Même demande, même réponse (graines fixées).
- Un code de sortie non nul, ou plus de 30 min pour un appel, est un échec.

Sur `main` depuis la fusion de #103 : le nommage retenu par la factory, décrit ci-dessous. Sans assez de notes dans la demande, les règles de
l'appli (`scripts/nommage-regles.ts`), complétées par l'enchaînement entier du mode ultra, qui n'est lu que dans ce cas. L'appli en ligne, elle, garde ses règles : rien de
ce dossier n'y est appelé.

Les deux étages lisent les vols autrement que l'appli (`nativeFlights` de `src/analysis/types.ts`, allumé par `scripts/natif.ts`,
`nommage-traits.ts` et `nommage-regles.ts`) : un vol qui passe dans un trou de la pose est gardé, un vol que la chute libre n'explique pas ne
l'est pas, un corps vu de profil garde son centre de masse. L'option est éteinte par défaut : l'appli trouve les mêmes sauts qu'avant (#105).

Avec assez de notes, `classifieur.py` donne à chaque figure possible d'un saut une valeur, et `serie.py` choisit la suite de figures : une
figure part de la position (debout, assis, dos, ventre) où la précédente est arrivée. Cette position s'apprend des notes elles-mêmes, qui la
disent, et de la posture du corps autour de chaque contact (`src/eval/bedPosture.ts` : tronc, cuisses, jambes, hauteur des hanches). Un
enchaînement impossible coûte sans être interdit.

L'ordre des genres (saut droit, groupé ou carpé, vrille, figure simple, salto) compte aussi un peu, d'après les suites que montrent les notes
(`suites_de_genres`) : un saut droit suit souvent un autre saut droit, presque jamais un groupé. Sans notes, aucun effet.

Les notes montrent peu chaque salto. `synthese.py` en fabrique donc : un corps articulé saute, tourne et vrille devant une caméra, et ses points,
abîmés comme la chaîne les lit, passent par les mêmes mesures que les vrais sauts. Le classifieur les apprend avec moins de poids que les notes
(`POIDS_SYNTHESE`). Les figures fabriquées sont une liste écrite dans le code, sans lien avec les notes. Le tirage est fixé : ces
sauts sont toujours les mêmes. Ils sont donc mesurés d'avance et livrés dans `synthese.npz` (des nombres calculés, rien d'une vidéo ni d'une
note), avec l'empreinte du code qui les a produits. Quand ce code change (`synthese.py`, `serie.py`, `classifieur.py`, ou ce que
`scripts/nommage-traits.ts` importe, textes affichés exceptés), `make nommage-test` échoue : `python tools/nommage/livraison.py` refait le
fichier, à commiter. Entre-temps, `nommer.py` les mesure lui-même, une fois par code, et le dit.

Chaque saut noté sert aussi une seconde fois, lu de la fin au début (`src/eval/backwards.ts`) : un salto arrière devient un salto avant, une
arrivée assis devient un départ assis. Une figure que personne n'a notée ne s'apprend pas ainsi. Ces lectures sont gardées elles aussi.

Un seul modèle note la figure entière, sur les mesures du saut et sur sa ressemblance à chaque saut noté.

Le salto se lit sur le tronc, suivi du départ à la réception (`src/eval/flightTurn.ts`), même quand la figure part du dos ou arrive sur le
ventre : l'appli, elle, ne donne alors aucun tour. Avant ou arrière, c'est le sens de ce tour et le côté où l'athlète regarde **en partant** :
avec une demi-vrille, il regarde de l'autre côté à l'arrivée, et son regard sur le saut entier ne dit plus rien. Regard gardé ou changé d'un
bout à l'autre : un nombre pair ou impair de demi-vrilles.

Les demi-vrilles se lisent aussi sur le tour du corps autour de sa longueur (`src/eval/bodyTurn.ts`) : la largeur des épaules et des hanches,
avec son signe, dit s'il est de face ou de dos, le nez dit de quel côté. Le salto n'y change rien : tout est mesuré en travers du tronc.

## `amont.py` : l'étage « amont » seulement

```
python tools/nommage/amont.py --video <fichier> --id <id> --sortie <dossier> [--max <secondes>]
```

Analyse une vidéo en natif, sans navigateur, et écrit `<dossier>/<id>.pose.json` au format des analyses de l'appli
(`trampovision.pose-series`, avec `source.videoId` égal à `<id>`), que `nommer.py` et l'ancien banc savent lire. Le juge
chronomètre l'appel entier. `--max` : seulement les premières secondes (garde-fou du club).

La chaîne native (piste E5) lit deux images par passage du détecteur, dans le couloir où ça bouge : une image sur deux d'abord,
puis celles qu'elle a sautées là où le sauteur est perdu. Elle choisit le sauteur sur
les boîtes (`src/analysis/nativeChain.ts`, `jumperChain.ts`) et ne lit la pose que pour lui. Un seul athlète par vidéo, pas de
synchronisé. Une expérience « amont » sans ce fichier échoue en le disant.

Le détecteur perd souvent le sauteur en plein salto, la tête en bas et le corps fermé, là où le modèle de pose le lit encore bien si on lui
dit où regarder. Entre deux vues du sauteur séparées de 1,8 s au plus, la pose le suit donc d'une image à la suivante, depuis les deux bords.
Le trou n'est comblé que si les deux suivis se rejoignent sur le même corps, ou si celui qui vient d'avant retrouve plus loin le sauteur vu
par le détecteur ; sinon rien n'est ajouté.

Une vidéo n'est décodée qu'une fois : sur un film de téléphone, c'est le décodage qui coûte le plus. Les images utiles (celles du détecteur, dix
par seconde) sont gardées en JPEG, en mémoire puis dans un dossier temporaire ; le détecteur, le suivi dans les trous et la pose les y
reprennent. La pose est lue à la même cadence, et ses points avancent en ligne droite entre deux images. Une piste ne passe jamais à quelqu'un
trois fois plus petit ou plus grand : un passant au fond, au pied de la toile. `amont.py` range aussi à la fin de ses poses (`nommage`) ce que
`nommer.py` lit de chaque saut, avec l'empreinte du code qui l'a mesuré : `nommer.py` ne refait ce calcul que pour des poses venues
d'ailleurs ou d'un autre code.

Rien n'attend son tour : pendant que le détecteur lit encore, la pose lit d'avance, sur la moitié des processeurs, les images déjà sûres ;
le plan final reprend ces poses et ne lit que le reste. Les poses rendues sont les mêmes que si tout se suivait.

Les scripts Node des deux programmes sont assemblés une fois par `paquet.py` (sous `node_modules/.cache`, au nom de l'empreinte des
sources) : ils démarrent en 0,2 s au lieu de 2 à 3.
