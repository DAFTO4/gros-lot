# Visuels définitifs de la séquence — mode d'emploi

La séquence des coulisses (la vie de l'animal au défilement) attend tes
visuels Google Flow. Tout est préparé : le jour où tu les déposes,
l'intégration prend quelques minutes.

## Ce que tu exportes depuis Flow

- **Format** : JPG ou PNG, peu importe, le script convertit.
- **Dimensions** : 1600 px de large minimum conseillés (le site sert
  1600 px ; plus grand ne sert à rien, plus petit sera flou en plein écran).
- **Même ratio pour toutes les images** (par exemple 16:9 partout) :
  la séquence affiche chaque image entière, jamais recadrée ; des ratios
  mélangés feraient sauter le cadre. Le fond de chaque image se prolonge
  jusqu'aux bords de l'écran (la couleur du coin haut-gauche est reprise),
  donc un fond uni et constant d'une image à l'autre donne le meilleur rendu.
- **Nombre** : 50 visé, mais n'importe quel nombre fonctionne. Les légendes
  (Naissance → Commande suivante), les flashes et la hauteur de défilement
  sont proportionnels : avec moins d'images, la séquence défile plus vite,
  c'est tout.
- **Noms de fichiers** : n'importe lesquels, à condition que leur ordre
  alphabétique-numérique soit l'ordre de la séquence (`1`, `2`, … `10`
  fonctionne, le tri est naturel).

## Où déposer

Dans le dossier **`visuels-flow/`** à la racine du dépôt
(`site-a-publier/visuels-flow/`). Il est ignoré par git : les bruts ne
seront jamais commités par accident.

## Retouche de cohérence (avant intégration)

Les images après les 6 premières ont besoin d'une retouche systématique :
fond blanc pur (texture diagonale supprimée), animal réduit à une échelle
constante, ligne de sol commune. L'outil `outils/retoucher-visuels.py`
l'automatise (prérequis : `pip install Pillow numpy`). Les 6 premières,
référence de cohérence, ne sont pas touchées ; les positions déjà à la
bonne échelle ne reçoivent que le fond. Simulation par défaut, rapport et
planche-contact de contrôle dans le dossier de sortie :

```
python outils/retoucher-visuels.py visuels-flow --references 6 --sans-echelle-pour 7-9,19-29 --apercus --masques
python outils/retoucher-visuels.py visuels-flow --references 6 --sans-echelle-pour 7-9,19-29 --apercus --masques --appliquer
```

Contrôler `visuels-flow-retouche/controle/planche-contact.jpg` et le
rapport (alertes par image), puis intégrer le dossier retouché.
Restent manuelles : les régénérations (écornage, croissance, continuité
suspendue) et les défauts dans le sujet lui-même.

## La commande unique

Depuis la racine du dépôt, dans un terminal :

```
python outils/integrer-visuels.py visuels-flow-retouche              ← simulation, rien n'est écrit
python outils/integrer-visuels.py visuels-flow-retouche --appliquer --definitif
```

Ou simplement : dis à ALICE « les visuels Flow sont déposés, intègre-les ».

Le script trie, renomme `vache-001…`, redimensionne à 1600 px, compresse
en JPG + WebP, met à jour `FRAMES.n` dans la page, retire la mention
« images provisoires » du pied de page (option `--definitif`), et rapporte
les poids avant/après. Les anciennes frames sont sauvegardées hors du
dépôt (`sauvegarde-frames-<date>/` à côté de `site-a-publier/`) avant
remplacement : retour arrière possible.

## À vérifier sur téléphone après intégration

1. Servir le site en local (`python -m http.server 8765` dans
   `site-a-publier/`, puis l'IP locale de CUBE sur le téléphone).
2. Faire le parcours : utiliser la vache ou refuser, entrer dans les
   coulisses, défiler toute la séquence.
3. Contrôler : compteur `001/050`, légendes au bon moment (Naissance au
   début, Commande suivante à la fin), aucun saut de cadre, défilement
   fluide en 4G réelle si possible.
4. Puis committer (`epluche/frames/` + `epluche/index.html`) et publier
   comme d'habitude — avant de semer les chutes de cuir.

## Plan B : VACHELIFE (17 images), si Flow tarde

Les 17 images de `VACHELIFE/` (0 à 16, ~2720×1530, vie de l'animal dans
le vide blanc) peuvent alimenter la séquence telles quelles :

```
python outils/integrer-visuels.py "..\VACHELIFE" --appliquer
```

Mesuré en simulation le 2026-12-19 : 20 231 Ko bruts → **280 Ko en WebP**
(16 Ko/image), 1 207 Ko en JPG de repli. `FRAMES.n` passe à 17, les
légendes restent proportionnelles (chaque légende couvre ~1 à 3 images),
la hauteur de défilement tombe à 17 × 18 + 100 = 406 vh au lieu de
1 000 vh : séquence plus courte et plus dense. Ne pas mettre
`--definitif` dans ce cas : la mention « images provisoires » reste
vraie tant que ce n'est pas la séquence Flow. Prêt à exécuter sur ton
mot, rien n'a été appliqué.

## Le mécanisme, en bref (vérifié le 2026-12-19)

- Frames attendues : `epluche/frames/vache-001.jpg` … `vache-NNN.jpg`,
  WebP du même nom servi en priorité si le navigateur le lit, repli JPG
  automatique si le `.webp` est absent ou illisible.
- Actuellement : 50 JPG 1600×1000, 34,9 à 59,1 Ko pièce, 2 253 Ko au
  total, aucun WebP encore généré (l'ancien `convertir-frames.py` reste
  utilisable pour ça seul).
- `FRAMES = {n:50, flash:[.714,.98], vh:18}` dans `epluche/index.html` :
  `n` est le seul chiffre à changer ; `flash` = part de séquence qui
  surgit pendant la commande ; `vh` = hauteur de défilement par image.
- Légendes `CAPTIONS` en parts de séquence (0 → 1), flashes `LIGHTS`
  idem : tout suit `n` automatiquement.
- Chargement : rien au départ (l'arrivée par QR reste légère) ; les
  images de flash sont préchargées quand l'atelier approche (sauf
  économie de données / 2G), puis chargement progressif au défilement
  (image courante + 2 suivantes), image la plus proche affichée en
  attendant si le réseau traîne.
- Mention à retirer à l'intégration définitive, pied de page :
  « Séquence d'images : images provisoires, en attente des visuels
  définitifs. » (le script le fait avec `--definitif`).
