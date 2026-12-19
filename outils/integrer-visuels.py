#!/usr/bin/env python3
# Intègre les visuels définitifs de la séquence des coulisses (Google Flow,
# ou plan B VACHELIFE) dans le site Chuchote™, en une commande.
#
# Ce que fait le script :
#   1. prend toutes les images d'un dossier source (n'importe quels noms,
#      jpg/jpeg/png/webp/tif/bmp), triées dans l'ordre naturel des noms
#      (1, 2, ... 10, 11 — pas 1, 10, 11, 2) ;
#   2. les renomme vache-001, vache-002, ... dans epluche/frames/ ;
#   3. les redimensionne à 1600 px de large maximum (jamais d'agrandissement)
#      et les compresse en JPG + WebP (le site sert le WebP si le navigateur
#      le lit, sinon repli JPG automatique) ;
#   4. met à jour FRAMES.n dans epluche/index.html (le seul chiffre à changer,
#      les légendes et les flashes sont proportionnels, rien d'autre à toucher) ;
#   5. rapporte les poids avant/après et l'estimation de chargement en 4G.
#
# Sécurité : les anciennes frames sont sauvegardées hors du dépôt avant
# remplacement, et rien n'est écrit sans l'option --appliquer.
#
# Usage, depuis la racine du dépôt :
#   python outils/integrer-visuels.py visuels-flow              (simulation)
#   python outils/integrer-visuels.py visuels-flow --appliquer  (pour de vrai)
#   python outils/integrer-visuels.py visuels-flow --appliquer --definitif
#       (en plus : retire la mention « images provisoires » du pied de page)
# Prérequis : pip install Pillow
import argparse
import datetime
import pathlib
import re
import shutil
import sys

try:
    from PIL import Image, ImageOps
except ImportError:
    sys.exit("Pillow manquant : pip install Pillow")

FORMATS = {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff", ".bmp"}
RACINE = pathlib.Path(__file__).resolve().parent.parent


def tri_naturel(p: pathlib.Path):
    # « image2 » avant « image10 » : les nombres du nom comptent comme nombres.
    return [int(t) if t.isdigit() else t.lower()
            for t in re.split(r"(\d+)", p.stem)]


def ko(n):
    return f"{n / 1024:,.0f} Ko".replace(",", " ")


def main():
    ap = argparse.ArgumentParser(
        description="Intègre les visuels de séquence (Flow/VACHELIFE) dans le site.")
    ap.add_argument("source", help="dossier des visuels bruts (Flow ou VACHELIFE)")
    ap.add_argument("--appliquer", action="store_true",
                    help="écrire pour de vrai (sans : simulation seule)")
    ap.add_argument("--definitif", action="store_true",
                    help="retirer aussi la mention « images provisoires »")
    ap.add_argument("--largeur", type=int, default=1600,
                    help="largeur max en px (défaut 1600, comme les frames actuelles)")
    ap.add_argument("--qualite-jpg", type=int, default=80)
    ap.add_argument("--qualite-webp", type=int, default=78)
    ap.add_argument("--sortie", default=str(RACINE / "epluche" / "frames"),
                    help="dossier des frames du site")
    ap.add_argument("--index", default=str(RACINE / "epluche" / "index.html"),
                    help="page où mettre à jour FRAMES.n")
    args = ap.parse_args()

    source = pathlib.Path(args.source)
    if not source.is_dir():
        sys.exit(f"Dossier source introuvable : {source}")
    images = sorted((p for p in source.iterdir()
                     if p.is_file() and p.suffix.lower() in FORMATS),
                    key=tri_naturel)
    if not images:
        sys.exit(f"Aucune image ({', '.join(sorted(FORMATS))}) dans {source}")

    sortie = pathlib.Path(args.sortie)
    index = pathlib.Path(args.index)
    n = len(images)
    print(f"{n} visuels trouvés dans {source} :")
    for i, p in enumerate(images, 1):
        print(f"  {i:3d}. {p.name}  ->  vache-{i:03d}.jpg/.webp")
    if n != 50:
        print(f"\nNote : {n} images au lieu de 50. Aucun problème technique :")
        print("les légendes, les flashes et la hauteur de défilement sont")
        print("proportionnels. La séquence défilera simplement plus vite")
        print("(hauteur totale = n × 18 vh + 100 vh).")

    # Dimensions et homogénéité : la séquence est dessinée image entière,
    # jamais recadrée ; des ratios différents feraient « sauter » le cadre.
    ratios = set()
    for p in images:
        with Image.open(p) as im:
            ratios.add(round(im.width / im.height, 2))
    if ratios and max(ratios) - min(ratios) > 0.03:
        print(f"\nAttention : ratios d'image mélangés {sorted(ratios)}.")
        print("Le cadre sautera d'une image à l'autre. Mieux vaut exporter")
        print("toutes les images au même format depuis Flow.")

    poids_source = sum(p.stat().st_size for p in images)
    anciennes = sorted(sortie.glob("vache-*.*")) if sortie.is_dir() else []
    poids_anciennes = sum(p.stat().st_size for p in anciennes)

    if not args.appliquer:
        # Simulation : compression en mémoire pour mesurer le poids réel.
        import io
        total_jpg = total_webp = 0
        for p in images:
            with Image.open(p) as im:
                im = ImageOps.exif_transpose(im).convert("RGB")
                if im.width > args.largeur:
                    im = im.resize((args.largeur,
                                    round(im.height * args.largeur / im.width)),
                                   Image.LANCZOS)
                for fmt, q in (("JPEG", args.qualite_jpg),
                               ("WEBP", args.qualite_webp)):
                    buf = io.BytesIO()
                    im.save(buf, fmt, quality=q,
                            **({"method": 6} if fmt == "WEBP" else {}))
                    if fmt == "JPEG":
                        total_jpg += buf.tell()
                    else:
                        total_webp += buf.tell()
        print(f"\nSIMULATION (rien n'a été écrit) :")
        print(f"  source brute        : {ko(poids_source)}")
        print(f"  frames actuelles    : {ko(poids_anciennes)} "
              f"({len(anciennes)} fichiers)")
        print(f"  après intégration   : {ko(total_webp)} en WebP "
              f"({ko(total_webp // n)}/image), {ko(total_jpg)} en JPG")
        print(f"  chargement 4G (~10 Mbit/s) de toute la séquence : "
              f"~{total_webp * 8 / 10_000_000:.1f} s en WebP "
              f"(chargée progressivement, jamais d'un bloc)")
        print("\nPour appliquer : relancer avec --appliquer")
        return

    # --- Application -----------------------------------------------------
    if anciennes:
        horodatage = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        sauvegarde = RACINE.parent / f"sauvegarde-frames-{horodatage}"
        sauvegarde.mkdir(parents=True, exist_ok=True)
        for p in anciennes:
            shutil.copy2(p, sauvegarde / p.name)
        print(f"\nAnciennes frames sauvegardées hors dépôt : {sauvegarde}")

    sortie.mkdir(parents=True, exist_ok=True)
    total_jpg = total_webp = 0
    for i, p in enumerate(images, 1):
        with Image.open(p) as im:
            im = ImageOps.exif_transpose(im).convert("RGB")
            if im.width > args.largeur:
                im = im.resize((args.largeur,
                                round(im.height * args.largeur / im.width)),
                               Image.LANCZOS)
            jpg = sortie / f"vache-{i:03d}.jpg"
            webp = sortie / f"vache-{i:03d}.webp"
            im.save(jpg, "JPEG", quality=args.qualite_jpg, optimize=True, progressive=True)
            im.save(webp, "WEBP", quality=args.qualite_webp, method=6)
            total_jpg += jpg.stat().st_size
            total_webp += webp.stat().st_size
    # Retirer les frames surnuméraires d'une séquence précédente plus longue.
    for p in sortie.glob("vache-*.*"):
        m = re.match(r"vache-(\d+)\.(jpg|webp)$", p.name)
        if m and int(m.group(1)) > n:
            p.unlink()

    # FRAMES.n : le seul chiffre à changer dans la page.
    html = index.read_text(encoding="utf-8")
    nouveau, nb = re.subn(r"(const FRAMES=\{n:)\d+", rf"\g<1>{n}", html)
    if nb != 1:
        sys.exit("FRAMES.n introuvable dans la page : frames écrites, "
                 "mais chiffre à corriger à la main.")
    if args.definitif:
        nouveau, nb2 = re.subn(
            r"\s*<p>Séquence d'images[^<]*images provisoires[^<]*</p>",
            "", nouveau)
        print("Mention « images provisoires » retirée."
              if nb2 else "Mention « images provisoires » déjà absente.")
    index.write_text(nouveau, encoding="utf-8", newline="")

    print(f"\n{n} images intégrées dans {sortie}")
    print(f"  avant : {ko(poids_source)} bruts, "
          f"{ko(poids_anciennes)} de frames sur le site")
    print(f"  après : {ko(total_webp)} en WebP ({ko(total_webp // n)}/image), "
          f"{ko(total_jpg)} en JPG de repli")
    print(f"  FRAMES.n = {n} dans {index.name}")
    print("\nReste à faire : tester sur téléphone (défilement des coulisses,")
    print("légendes, compteur 001/%03d), puis committer frames + page." % n)


if __name__ == "__main__":
    main()
