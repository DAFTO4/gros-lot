#!/usr/bin/env python3
# Convertit les images de la séquence (epluche/frames/vache-NNN.jpg)
# en WebP à côté des JPG. Le site choisit tout seul : WebP si le
# navigateur le lit et si le fichier existe, sinon repli JPG.
# Usage, depuis la racine du dépôt :  python outils/convertir-frames.py
# Prérequis : pip install Pillow
import pathlib, sys
try:
    from PIL import Image
except ImportError:
    sys.exit("Pillow manquant : pip install Pillow")

frames = pathlib.Path(__file__).resolve().parent.parent / "epluche" / "frames"
jpgs = sorted(frames.glob("vache-*.jpg"))
if not jpgs:
    sys.exit(f"Aucune image trouvée dans {frames}")
total_avant = total_apres = 0
for jpg in jpgs:
    webp = jpg.with_suffix(".webp")
    im = Image.open(jpg).convert("RGB")
    # 1600 px de large suffisent pour un plein écran de téléphone ;
    # décommente la ligne suivante si les visuels définitifs sont plus grands.
    # im.thumbnail((1600, 1600))
    im.save(webp, "WEBP", quality=78, method=6)
    total_avant += jpg.stat().st_size
    total_apres += webp.stat().st_size
    print(f"{jpg.name} {jpg.stat().st_size//1024} Ko -> {webp.name} {webp.stat().st_size//1024} Ko")
print(f"\n{len(jpgs)} images : {total_avant//1024} Ko (JPG) -> {total_apres//1024} Ko (WebP), "
      f"-{100 - round(100*total_apres/total_avant)} %")
print("Pense à committer les .webp avec les .jpg : le site sert les deux.")
