#!/usr/bin/env python3
# Retouche automatique des visuels Google Flow de la séquence Chuchote™,
# AVANT intégration par outils/integrer-visuels.py.
#
# Ce que fait le script, image par image :
#   1. fond : détecte le fond clair (pixels clairs peu saturés, seuil
#      adaptatif calé sur la teinte mesurée aux bords de chaque image),
#      le remplace par un blanc pur #ffffff (ou la teinte mesurée sur les
#      images de référence) — la texture diagonale et le blanc cassé du
#      fond disparaissent, sans toucher au sujet (masque du sujet dilaté
#      puis adouci, bord en fondu, pas de halo) ;
#   2. échelle et position : détecte la boîte englobante du sujet, puis
#      repose chaque image sur un canevas 16:9 où le sujet occupe une
#      fraction cible de la largeur (défaut 35 %), centré horizontalement
#      et ancré sur une ligne de sol commune ;
#   3. homogénéisation : balance des blancs sur le fond (neutralise la
#      dominante colorée, sans changer la luminosité) et contraste doux
#      identique pour toutes les images ;
#   4. rapport par image : taille du sujet avant/après, fond avant/après,
#      alertes (sujet touchant un bord, masque douteux, image quasi
#      blanche traitée en blanc pur, agrandissement nécessaire...).
#
# Pourquoi 35 % par défaut : les images de référence 1-6 (veau) font
# 20-25 % de la largeur. Garder l'adulte à 20-25 % le rendrait peu
# lisible et effacerait la croissance ; 35 % laisse l'animal petit dans
# le vide (la DA de la séquence) tout en rendant le marquage, la boiterie
# ou la carcasse lisibles sur téléphone. Réglable avec --echelle, ou
# --echelle auto pour reprendre exactement l'échelle des références.
#
# Les N premières images (--references 6) ne sont pas touchées : copiées
# telles quelles, elles servent à mesurer le fond, la ligne de sol et le
# centrage appliqués aux suivantes.
#
# Sécurité : simulation par défaut (rien n'est écrit, le rapport est
# calculé pour de vrai en mémoire), originaux jamais écrasés, sortie
# dans un dossier séparé, refus d'écraser une sortie existante sans
# --ecraser-sortie.
#
# Usage, depuis la racine du dépôt :
#   python outils/retoucher-visuels.py visuels-flow
#       (simulation : rapport seul)
#   python outils/retoucher-visuels.py visuels-flow --appliquer
#       (écrit visuels-flow-retouche/, prêt pour integrer-visuels.py)
#   python outils/integrer-visuels.py visuels-flow-retouche --appliquer --definitif
#
# Prérequis : pip install Pillow numpy
# (aucune autre dépendance : pas d'opencv, pas de rembg — le fond clair
#  uni des exports Flow se détecte par seuillage + composantes connexes)
import argparse
import csv
import pathlib
import re
import shutil
import sys

try:
    import numpy as np
    from PIL import Image, ImageDraw, ImageFilter, ImageOps
except ImportError as e:
    sys.exit(f"Dépendance manquante ({e.name}) : pip install Pillow numpy")

FORMATS = {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff", ".bmp"}
LARGEUR_ANALYSE = 1024  # le masque est calculé à cette largeur max, puis agrandi


# --------------------------------------------------------------------------
# Petits utilitaires
# --------------------------------------------------------------------------

def tri_naturel(p: pathlib.Path):
    # Même tri que integrer-visuels.py : « image2 » avant « image10 ».
    return [int(t) if t.isdigit() else t.lower()
            for t in re.split(r"(\d+)", p.stem)]


def hex_de(rgb):
    return "#" + "".join(f"{int(round(c)):02x}" for c in rgb)


def rgb_de_hex(s):
    s = s.lstrip("#")
    if len(s) != 6:
        raise argparse.ArgumentTypeError(f"couleur invalide : #{s} (attendu #rrggbb)")
    return tuple(int(s[i:i + 2], 16) for i in (0, 2, 4))


def parse_positions(s):
    """« 7-9,19,21-29 » -> ensemble de positions 1-indexées."""
    positions = set()
    for morceau in s.split(","):
        morceau = morceau.strip()
        if not morceau:
            continue
        m = re.fullmatch(r"(\d+)(?:-(\d+))?", morceau)
        if not m:
            raise argparse.ArgumentTypeError(f"positions invalides : {s!r} (ex. 7-9,19)")
        debut = int(m.group(1))
        fin = int(m.group(2)) if m.group(2) else debut
        if debut < 1 or fin < debut:
            raise argparse.ArgumentTypeError(f"positions invalides : {s!r}")
        positions.update(range(debut, fin + 1))
    return positions


def fraction_ou_auto(s):
    if s.lower() == "auto":
        return "auto"
    try:
        v = float(s.replace(",", "."))
    except ValueError:
        raise argparse.ArgumentTypeError(f"fraction invalide : {s!r} (ex. 0.35 ou auto)")
    if not 0.02 <= v <= 0.98:
        raise argparse.ArgumentTypeError(f"fraction hors limites : {v} (entre 0.02 et 0.98)")
    return v


# --------------------------------------------------------------------------
# Masque du sujet (numpy + Pillow uniquement)
# --------------------------------------------------------------------------

def composantes(mask):
    """Étiquette les composantes connexes (8-connexité) d'un masque booléen.

    Segments (run-length) extraits en vectorisé + union-find : rapide
    sans scipy. Renvoie (etiquettes int32, liste de dicts
    area/bbox/touche_bord).
    """
    h, w = mask.shape
    etiquettes = np.zeros((h, w), dtype=np.int32)
    # Débuts/fins de segments, ligne par ligne, en vectorisé.
    pad = np.zeros((h, w + 2), bool)
    pad[:, 1:-1] = mask
    diff = np.diff(pad.astype(np.int8), axis=1)
    debuts_y, debuts_x = np.where(diff == 1)
    fins_y, fins_x = np.where(diff == -1)
    fins_x = fins_x - 1
    n_seg = len(debuts_x)
    if n_seg == 0:
        return etiquettes, []
    parent = list(range(n_seg + 1))  # étiquettes de segments : 1..n_seg

    def racine(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def unir(a, b):
        ra, rb = racine(a), racine(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    # Union des segments qui se recouvrent (à 1 px près) d'une ligne à l'autre.
    par_ligne = {}
    for idx in range(n_seg):
        par_ligne.setdefault(int(debuts_y[idx]), []).append(idx)
    for y, idxs in par_ligne.items():
        prec = par_ligne.get(y - 1)
        if not prec:
            continue
        j = 0
        for idx in idxs:
            x0, x1 = debuts_x[idx], fins_x[idx]
            while j < len(prec) and fins_x[prec[j]] < x0 - 1:
                j += 1
            k = j
            while k < len(prec) and debuts_x[prec[k]] <= x1 + 1:
                unir(idx + 1, prec[k] + 1)
                k += 1
    for idx in range(n_seg):
        etiquettes[debuts_y[idx], debuts_x[idx]:fins_x[idx] + 1] = idx + 1

    racines = np.array([racine(i) for i in range(n_seg + 1)], dtype=np.int32)
    uniques, compactes = np.unique(racines[1:], return_inverse=True)
    table = np.zeros(n_seg + 1, dtype=np.int32)
    table[1:] = compactes + 1
    etiquettes = table[etiquettes]
    n = len(uniques)

    aires = np.bincount(etiquettes.ravel(), minlength=n + 1)
    ys, xs = np.where(etiquettes > 0)
    ets = etiquettes[ys, xs]
    xmin = np.full(n + 1, w); xmax = np.full(n + 1, -1)
    ymin = np.full(n + 1, h); ymax = np.full(n + 1, -1)
    np.minimum.at(xmin, ets, xs); np.maximum.at(xmax, ets, xs)
    np.minimum.at(ymin, ets, ys); np.maximum.at(ymax, ets, ys)
    stats = [{
        "etiquette": et,
        "aire": int(aires[et]),
        "bbox": (int(xmin[et]), int(ymin[et]), int(xmax[et]), int(ymax[et])),
        "touche_bord": bool(xmin[et] == 0 or ymin[et] == 0
                            or xmax[et] == w - 1 or ymax[et] == h - 1),
    } for et in range(1, n + 1)]
    return etiquettes, stats


def _glisser(mask, rayon, axe, operation):
    """Max (dilatation) ou min (érosion) glissant séparable, vectorisé."""
    if rayon <= 0:
        return mask
    pad_width = [(0, 0), (0, 0)]
    pad_width[axe] = (rayon, rayon)
    # Bord répliqué : un sujet qui touche le bord n'est pas rongé.
    pad = np.pad(mask, pad_width, mode="edge")
    sortie = None
    for d in range(2 * rayon + 1):
        fenetre = [slice(None), slice(None)]
        fenetre[axe] = slice(d, d + mask.shape[axe])
        vue = pad[tuple(fenetre)]
        sortie = vue.copy() if sortie is None else operation(sortie, vue)
    return sortie


def dilater(mask, rayon):
    return _glisser(_glisser(mask, rayon, 1, np.maximum), rayon, 0, np.maximum)


def eroder(mask, rayon):
    return _glisser(_glisser(mask, rayon, 1, np.minimum), rayon, 0, np.minimum)


def fermer(mask, rayon):
    """Fermeture morphologique : relie les fragments du contour du sujet."""
    return eroder(dilater(mask, rayon), rayon)


def bbox_de(mask):
    ys, xs = np.where(mask)
    if len(xs) == 0:
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())


def analyser(im_petite, seuil_ecart, saturation_max):
    """Analyse une image réduite : fond mesuré, masques, alertes.

    Principe : le fond Flow est clair et peu saturé (blanc cassé, texture
    diagonale claire). Le « cœur » du sujet = tout le reste (ombrages du
    pelage, œil, sabots, marquage, rail...). On nettoie le cœur des
    composantes parasites (lignes de texture touchant les bords, poussière),
    on ferme le contour, puis on construit une silhouette approchée
    (remplissage ligne/colonne) : le pelage blanc à l'intérieur du corps,
    indétectable pixel par pixel, y sera dé-texturé en douceur au lieu
    d'être effacé. Un élément sombre traversant toute l'image (rail de
    suspension) est conservé dans le masque mais exclu de la boîte qui
    sert au calcul d'échelle.
    """
    a = np.asarray(im_petite).astype(np.float32)
    h, w = a.shape[:2]
    lum = a.mean(axis=2)
    sat = a.max(axis=2) - a.min(axis=2)

    # Fond mesuré sur l'anneau des bords (médiane : insensible au sujet
    # même s'il touche un bord, et à la texture).
    anneau = max(2, round(min(w, h) * 0.02))
    bords = np.concatenate([
        a[:anneau].reshape(-1, 3), a[-anneau:].reshape(-1, 3),
        a[:, :anneau].reshape(-1, 3), a[:, -anneau:].reshape(-1, 3)])
    fond_mesure = np.median(bords, axis=0)
    fond_lum = float(fond_mesure.mean())
    lum_bords = bords.mean(axis=1)
    # Amplitude de la texture dans le fond : écart inter-décile aux bords.
    texture = float(np.percentile(lum_bords, 95) - np.percentile(lum_bords, 5))
    # Seuil calé sur les bandes claires du fond (85e percentile des bords) :
    # la médiane est tirée vers le bas par la texture et le vignettage,
    # ce qui rendrait le seuil trop bas et le cœur du sujet trop maigre.
    fond_clair = float(np.percentile(lum_bords, 85))
    seuil = fond_clair - seuil_ecart
    fond_probable = (lum >= seuil) & (sat <= saturation_max)
    coeur = ~fond_probable

    # Élément traversant (rail de suspension, câble) : lignes ou colonnes
    # presque entièrement « cœur ». On le détache avant l'analyse en
    # composantes, sinon il fusionne avec le sujet suspendu et fausse
    # sa boîte englobante. Il reste dans le masque de protection.
    lignes_pleines = coeur.mean(axis=1) > 0.85
    colonnes_pleines = coeur.mean(axis=0) > 0.85
    traversant_brut = coeur & (lignes_pleines[:, None] | colonnes_pleines[None, :])
    if traversant_brut.any():
        coeur = coeur & ~traversant_brut

    vide = {"fond_mesure": fond_mesure, "fond_clair": fond_clair,
            "texture": texture, "seuil": seuil,
            "masque": np.zeros((h, w), bool),
            "silhouette": np.zeros((h, w), bool),
            "ombre": np.zeros((h, w), bool), "bbox": None,
            "couverture": 0.0, "alertes": ["aucun sujet détecté"]}
    etiquettes, stats = composantes(coeur)
    if not stats:
        return vide

    alertes = []
    aire_totale = h * w
    plus_grande = max(s["aire"] for s in stats)
    # Luminance moyenne par composante : distingue un rail sombre d'une
    # ligne de texture claire qui traverse l'image.
    sommes = np.bincount(etiquettes.ravel(), weights=lum.ravel(),
                         minlength=len(stats) + 1)
    garde = np.zeros((h, w), bool)
    traversant = traversant_brut.copy()
    if traversant.any():
        alertes.append("élément traversant sombre conservé (rail ?) : "
                       "exclu du calcul d'échelle ; si l'image doit garder "
                       "son cadrage, la traiter en fond seul "
                       "(--sans-echelle-pour)")
    for s in stats:
        x0, y0, x1, y1 = s["bbox"]
        bw, bh = x1 - x0 + 1, y1 - y0 + 1
        remplissage = s["aire"] / (bw * bh)
        lum_moy = sommes[s["etiquette"]] / s["aire"]
        if s["aire"] < max(12, aire_totale * 0.0002):
            continue  # poussière / bruit de compression
        if (bw > 0.9 * w or bh > 0.9 * h) and remplissage < 0.30:
            if lum_moy < fond_lum - 45:
                # Rail, câble, horizon sombre : élément de scène à garder,
                # mais pas le sujet — exclu du calcul d'échelle.
                traversant |= etiquettes == s["etiquette"]
                alertes.append("élément traversant sombre conservé (rail ?) : "
                               "exclu du calcul d'échelle ; si l'image doit "
                               "garder son cadrage, la traiter en fond seul "
                               "(--sans-echelle-pour)")
            # Sinon : ligne de texture ou vignettage, écartée.
            continue
        if s["aire"] < 0.01 * plus_grande and s["aire"] < aire_totale * 0.001:
            continue  # tache de fond minuscule
        garde |= etiquettes == s["etiquette"]

    if not garde.any() and not traversant.any():
        return vide
    if not garde.any():
        garde = traversant.copy()
        traversant[:] = False
        alertes.append("masque douteux : seul l'élément traversant a été détecté")

    # Fermeture : relie œil/ombrages/contour en un seul corps.
    rayon = max(2, round(w * 0.004))
    corps = fermer(garde, rayon)
    etiquettes, stats = composantes(corps)
    if stats:
        plus_grande = max(s["aire"] for s in stats)
        significatif = np.zeros((h, w), bool)
        for s in stats:
            if s["aire"] >= 0.03 * plus_grande:
                significatif |= etiquettes == s["etiquette"]
        corps = significatif

    bbox = bbox_de(corps)
    # Boîte du sujet robuste à l'ombre au sol : l'ombre portée, grise et
    # peu saturée, peut être assez sombre pour entrer dans le cœur et
    # gonfler la boîte (mesuré sur VACHELIFE 16 : 40 % avec ombre,
    # 32 % sans). On l'exclut du calcul d'échelle/ancrage — elle reste
    # dans le masque, donc conservée à l'image.
    if bbox:
        x0, y0, x1, y1 = bbox
        zone_basse = np.zeros((h, w), bool)
        zone_basse[int(y1 - 0.35 * (y1 - y0)):, :] = True
        ombre_probable = (sat < 20) & (lum > seuil - 30) & zone_basse
        bbox_sans_ombre = bbox_de(corps & ~ombre_probable)
        if bbox_sans_ombre:
            bbox = bbox_sans_ombre
    # Silhouette approchée : intersection du remplissage par ligne et par
    # colonne. Elle couvre le pelage blanc intérieur au corps ; le vide
    # entre les pattes y entre aussi, mais il y sera dé-texturé vers le
    # blanc (voir retoucher), pas conservé tel quel.
    silhouette = corps.copy()
    if bbox:
        lignes = np.where(corps.any(axis=1))[0]
        cols = np.where(corps.any(axis=0))[0]
        rempl_ligne = np.zeros((h, w), bool)
        rempl_col = np.zeros((h, w), bool)
        for y in lignes:
            xs = np.where(corps[y])[0]
            rempl_ligne[y, xs.min():xs.max() + 1] = True
        for x in cols:
            ys = np.where(corps[:, x])[0]
            rempl_col[ys.min():ys.max() + 1, x] = True
        silhouette = (rempl_ligne & rempl_col) | corps
        silhouette = fermer(silhouette, max(2, round(w * 0.006)))

    couverture = float(corps.mean())
    if bbox:
        x0, y0, x1, y1 = bbox
        marge = max(2, round(w * 0.005))
        bords_touches = [nom for nom, touche in
                         (("gauche", x0 <= marge), ("droite", x1 >= w - 1 - marge),
                          ("haut", y0 <= marge), ("bas", y1 >= h - 1 - marge)) if touche]
        if bords_touches:
            alertes.append("sujet touche le bord " + "/".join(bords_touches)
                           + " (peut-être coupé à l'export, ou texture confondue)")
        remplissage = couverture * aire_totale / ((x1 - x0 + 1) * (y1 - y0 + 1))
        if remplissage < 0.05:
            alertes.append(f"masque douteux : boîte très peu remplie ({remplissage:.0%})")
    if couverture > 0.65:
        alertes.append(f"masque douteux : sujet = {couverture:.0%} de l'image")
    if 0 < couverture < 0.005:
        alertes.append(f"sujet minuscule ou quasi absent ({couverture:.2%} de l'image)")

    # Ombre douce au sol : fond probable mais nettement plus sombre que le
    # fond mesuré, sous le sujet. Conservée atténuée (ancrage au sol),
    # sauf --sans-ombre. Le flou appliqué plus tard gomme la texture
    # diagonale qui s'y mêle.
    ombre = np.zeros((h, w), bool)
    if bbox:
        x0, y0, x1, y1 = bbox
        bw, bh = x1 - x0 + 1, y1 - y0 + 1
        zone = np.zeros((h, w), bool)
        zx0 = max(0, int(x0 - 0.30 * bw)); zx1 = min(w, int(x1 + 0.30 * bw))
        zy0 = max(0, int(y1 - 0.35 * bh)); zy1 = min(h, int(y1 + 0.18 * bh))
        zone[zy0:zy1, zx0:zx1] = True
        ombre = (fond_probable & (lum < fond_lum - 9) & (lum > 140)
                 & zone & ~dilater(corps, max(1, round(w * 0.003))))

    return {"fond_mesure": fond_mesure, "fond_clair": fond_clair,
            "texture": texture, "seuil": seuil,
            "masque": corps | traversant, "silhouette": silhouette | traversant,
            "ombre": ombre, "bbox": bbox, "couverture": couverture,
            "alertes": alertes}


# --------------------------------------------------------------------------
# Retouche d'une image (pleine résolution)
# --------------------------------------------------------------------------

def masque_pleine_taille(masque_petit, taille, dilatation_px, fondu_px):
    """Agrandit le masque d'analyse, le dilate (protection du pelage blanc
    au-delà du cœur détecté) et adoucit son bord (fondu anti-halo).
    Renvoie un alpha float32 0..1 à la taille demandée."""
    im = Image.fromarray((masque_petit * 255).astype(np.uint8))
    im = im.resize(taille, Image.BILINEAR)
    if dilatation_px > 0:
        # Dilatation séparable sur le masque seuillé (MaxFilter est lent).
        binaire = np.asarray(im) > 127
        im = Image.fromarray((dilater(binaire, dilatation_px) * 255).astype(np.uint8))
    if fondu_px > 0:
        im = im.filter(ImageFilter.GaussianBlur(fondu_px))
    return np.asarray(im).astype(np.float32) / 255.0


def retoucher(im, analyse, fond_cible, args):
    """Fond remplacé + homogénéisation. Renvoie une image RGB même taille.

    Trois couches, de l'extérieur vers l'intérieur :
      1. hors silhouette : fond cible uni (texture et blanc cassé partis) ;
      2. dans la silhouette mais hors cœur détecté (pelage blanc, vide
         entre les pattes) : dé-texturage doux — tout écart au fond mesuré
         plus petit que la marge de texture est ramené au fond cible,
         les ombrages plus marqués sont conservés, décalés vers le blanc ;
      3. cœur du sujet : image d'origine corrigée, intacte.
    Les bords de couches sont fondus (pas de halo, pas de liseré).
    """
    w, h = im.size
    a = np.asarray(im).astype(np.float32)

    # Balance des blancs : neutralise la dominante du fond mesuré, gains
    # ramenés à moyenne 1 (aucun changement de luminosité), plafonnés.
    if not args.sans_balance:
        fond = analyse["fond_mesure"]
        if fond.min() > 40:
            gains = fond.mean() / fond
            gains = gains / gains.mean()
            gains = np.clip(gains, 0.94, 1.06)
            a = a * gains
    # Contraste doux identique pour toutes (pas d'auto-contraste par image,
    # qui ferait sauter la séquence), pivot haut pour protéger les blancs.
    if args.contraste != 1.0 or args.luminosite != 0:
        a = (a - 180.0) * args.contraste + 180.0 + args.luminosite
    a = np.clip(a, 0, 255)

    if args.sans_fond:
        return Image.fromarray(a.astype(np.uint8))

    cible = np.array(fond_cible, dtype=np.float32)
    sortie = np.broadcast_to(cible, (h, w, 3)).copy()

    # Couche 2 : dé-texturage dans la silhouette dilatée (le contour blanc
    # du pelage dépasse souvent le cœur détecté de quelques pixels).
    marge = args.marge_texture
    if marge is None:
        marge = float(np.clip(analyse["texture"] * 0.45, 6, 18))
    ecart = analyse["fond_clair"] - a           # > 0 : plus sombre que le fond clair
    ecart_net = np.maximum(ecart - marge, 0) * 1.12
    detexture = np.clip(cible - ecart_net, 0, 255)
    alpha_sil = masque_pleine_taille(
        analyse["silhouette"], (w, h),
        max(1, round(w * 0.006)), max(1.0, w * 0.003))[..., None]
    sortie = sortie * (1 - alpha_sil) + detexture * alpha_sil

    # Ombre douce conservée atténuée, sous le sujet uniquement : couleur
    # floutée (texture gommée) rapprochée du fond cible, alpha adouci.
    if not args.sans_ombre and analyse["ombre"].any():
        alpha_ombre = masque_pleine_taille(
            analyse["ombre"], (w, h), max(1, round(w * 0.004)),
            max(2.0, w * 0.008))
        alpha_ombre = (alpha_ombre * args.force_ombre)[..., None]
        flou = np.asarray(
            Image.fromarray(a.astype(np.uint8)).filter(
                ImageFilter.GaussianBlur(max(2.0, w * 0.006)))).astype(np.float32)
        couleur_ombre = cible * 0.45 + flou * 0.55
        sortie = sortie * (1 - alpha_ombre) + couleur_ombre * alpha_ombre

    # Couche 3 : cœur du sujet intact, bord fondu.
    alpha = masque_pleine_taille(
        analyse["masque"], (w, h),
        max(1, round(w * 0.003)), max(1.0, w * 0.002))[..., None]
    sortie = sortie * (1 - alpha) + a * alpha

    return Image.fromarray(np.clip(sortie, 0, 255).astype(np.uint8))


def poser_sur_canevas(im_retouchee, bbox_frac, fond_cible, args, echelle, sol, centre):
    """Repose le sujet sur un canevas 16:9 : fraction cible de la largeur,
    centrage horizontal, ligne de sol commune.
    bbox_frac : (x0, y0, x1, y1) du sujet en fractions de l'image source.
    Renvoie (image, infos dict)."""
    w_src, h_src = im_retouchee.size
    largeur_canevas = args.largeur_canevas or (w_src if w_src % 2 == 0 else w_src - 1)
    hauteur_canevas = round(largeur_canevas * 9 / 16)
    if hauteur_canevas % 2:
        hauteur_canevas -= 1

    x0, y0, x1, y1 = (bbox_frac[0] * w_src, bbox_frac[1] * h_src,
                      bbox_frac[2] * w_src, bbox_frac[3] * h_src)
    bw, bh = max(1.0, x1 - x0), max(1.0, y1 - y0)

    facteur = (echelle * largeur_canevas) / bw
    alertes = []
    # Plafond de hauteur : un sujet vertical (suspension, carcasse) ne doit
    # pas déborder du cadre même si sa largeur est sous la cible.
    # Le plafond tient compte de l'ancrage : ancré au sol à 68 %, un sujet
    # de 80 % de haut déborderait par le haut.
    if args.ancrage == "sol":
        hauteur_dispo = min(args.hauteur_max, sol - 0.04)
    elif args.ancrage == "haut":
        hauteur_dispo = min(args.hauteur_max, sol - 0.04)
    else:
        hauteur_dispo = min(args.hauteur_max, 0.92)
    facteur_max_h = (hauteur_dispo * hauteur_canevas) / bh
    if facteur > facteur_max_h:
        facteur = facteur_max_h
        alertes.append("échelle limitée par la hauteur "
                       f"(sujet vertical : {bw * facteur / largeur_canevas:.0%} "
                       f"de la largeur au lieu de {echelle:.0%})")
    if args.echelle_mode == "reduire-seulement" and facteur > 1.0:
        # Ne jamais agrandir : on repose à taille native, juste recentré.
        # (Le facteur reste relatif au canevas ; si le canevas a la même
        # largeur que la source, facteur 1 = taille d'origine.)
        facteur = min(facteur, largeur_canevas / w_src)
        alertes.append("sujet déjà sous la cible : non agrandi "
                       "(--echelle-mode reduire-seulement)")
    if facteur > 1.25:
        alertes.append(f"agrandissement ×{facteur:.2f} nécessaire "
                       "(perte de netteté possible, vérifier l'export Flow)")

    # Découpe autour du sujet, avec marge pour l'ombre au sol.
    marge_x, marge_haut, marge_bas = 0.25 * bw, 0.15 * bh, 0.20 * bh
    cx0 = max(0, int(x0 - marge_x)); cy0 = max(0, int(y0 - marge_haut))
    cx1 = min(w_src, int(x1 + marge_x)); cy1 = min(h_src, int(y1 + marge_bas))
    decoupe = im_retouchee.crop((cx0, cy0, cx1, cy1))
    nouvelle_taille = (max(1, round(decoupe.width * facteur)),
                       max(1, round(decoupe.height * facteur)))
    decoupe = decoupe.resize(nouvelle_taille, Image.LANCZOS)

    canevas = Image.new("RGB", (largeur_canevas, hauteur_canevas),
                        tuple(int(c) for c in fond_cible))
    # Position : centre du sujet sur `centre`, bas du sujet sur `sol`
    # (ou centre vertical si --ancrage centre, pour la suspension).
    sujet_cx = (x0 + bw / 2 - cx0) * facteur
    sujet_bas = (y1 - cy0) * facteur
    sujet_cy = (y0 + bh / 2 - cy0) * facteur
    px = round(centre * largeur_canevas - sujet_cx)
    if args.ancrage == "centre":
        py = round(0.5 * hauteur_canevas - sujet_cy)
    elif args.ancrage == "haut":
        py = round((1 - sol) * hauteur_canevas - (y0 - cy0) * facteur)
    else:  # sol
        py = round(sol * hauteur_canevas - sujet_bas)
    canevas.paste(decoupe, (px, py))

    infos = {
        "facteur": facteur,
        "largeur_apres": bw * facteur / largeur_canevas,
        "sol_apres": (py + sujet_bas) / hauteur_canevas,
        "centre_apres": (px + sujet_cx) / largeur_canevas,
        "alertes": alertes,
    }
    return canevas, infos


# --------------------------------------------------------------------------
# Programme principal
# --------------------------------------------------------------------------

def charger_petite(chemin):
    with Image.open(chemin) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
        petite = im.copy()
        petite.thumbnail((LARGEUR_ANALYSE, LARGEUR_ANALYSE), Image.LANCZOS)
        return im, petite


def mesurer_reference(chemin, args):
    """Mesures d'une image de référence : fond, échelle, sol, centre."""
    im, petite = charger_petite(chemin)
    analyse = analyser(petite, args.seuil_ecart, args.saturation_max)
    mesures = {"fond": analyse["fond_mesure"], "largeur": None,
               "sol": None, "centre": None, "ratio": im.width / im.height}
    if analyse["bbox"]:
        pw, ph = petite.size
        x0, y0, x1, y1 = analyse["bbox"]
        mesures["largeur"] = (x1 - x0) / pw
        mesures["sol"] = y1 / ph
        mesures["centre"] = (x0 + x1) / 2 / pw
    return mesures


def main():
    ap = argparse.ArgumentParser(
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Retouche automatique des visuels Flow Chuchote™ : fond blanc "
                    "pur (texture diagonale supprimée), échelle et ligne de sol "
                    "constantes sur canevas 16:9, homogénéisation douce. "
                    "S'insère avant integrer-visuels.py.",
        epilog="Exemples :\n"
               "  python outils/retoucher-visuels.py visuels-flow\n"
               "      simulation : rapport seul, rien n'est écrit\n"
               "  python outils/retoucher-visuels.py visuels-flow --appliquer\n"
               "      écrit visuels-flow-retouche/ (prêt pour integrer-visuels.py)\n"
               "  python outils/retoucher-visuels.py visuels-flow --appliquer \\\n"
               "      --references 6 --sans-echelle-pour 7-9,19-29\n"
               "      séquence complète : 1-6 intouchées, fond seul pour les\n"
               "      images déjà à la bonne échelle, échelle+fond pour le reste\n"
               "  python outils/integrer-visuels.py visuels-flow-retouche "
               "--appliquer --definitif")
    ap.add_argument("source", help="dossier des exports Flow bruts")
    ap.add_argument("--appliquer", action="store_true",
                    help="écrire pour de vrai (sans : simulation seule, rapport en mémoire)")
    ap.add_argument("--sortie", default=None,
                    help="dossier de sortie (défaut : <source>-retouche, à côté de la source)")
    ap.add_argument("--ecraser-sortie", action="store_true",
                    help="autoriser l'écrasement de fichiers déjà présents dans la sortie "
                         "(jamais les originaux)")
    ap.add_argument("--references", type=int, default=6, metavar="N",
                    help="les N premières images sont la référence de cohérence : "
                         "copiées telles quelles, et mesurées pour le fond/sol/centrage "
                         "(défaut 6 ; 0 pour n'en exempter aucune)")
    ap.add_argument("--reference", nargs="+", default=None, metavar="CHEMIN",
                    help="image(s) ou dossier de référence externes pour mesurer la "
                         "teinte de fond / le sol / l'échelle auto (prioritaire sur "
                         "les --references du dossier source)")
    ap.add_argument("--fond", default="blanc", metavar="blanc|auto|#rrggbb",
                    help="fond cible : blanc = #ffffff (défaut), auto = teinte mesurée "
                         "sur les références, ou une couleur #rrggbb")
    ap.add_argument("--echelle", type=fraction_ou_auto, default=0.35, metavar="FRACTION|auto",
                    help="largeur cible du sujet en fraction du canevas (défaut 0.35 ; "
                         "auto = échelle mesurée sur les références)")
    ap.add_argument("--echelle-mode", choices=["exact", "reduire-seulement"],
                    default="exact",
                    help="exact : tout sujet est amené à la cible, agrandissement compris ; "
                         "reduire-seulement : ne réduit que les sujets trop grands "
                         "(défaut exact)")
    ap.add_argument("--sans-echelle", action="store_true",
                    help="fond et homogénéisation seuls, cadrage d'origine conservé")
    ap.add_argument("--sans-echelle-pour", type=parse_positions, default=set(),
                    metavar="POSITIONS",
                    help="positions (1-indexées, ex. 7-9,19-29) à traiter en fond seul, "
                         "sans changement d'échelle ni de position")
    ap.add_argument("--images", type=parse_positions, default=None, metavar="POSITIONS",
                    help="ne traiter que ces positions (ex. 10-18) ; la sortie est alors "
                         "partielle, pas une séquence complète")
    ap.add_argument("--sol", type=fraction_ou_auto, default="auto", metavar="FRACTION|auto",
                    help="ligne de sol : bas du sujet en fraction de la hauteur du canevas "
                         "(défaut auto = mesurée sur les références, sinon 0.72)")
    ap.add_argument("--centre", type=fraction_ou_auto, default="auto", metavar="FRACTION|auto",
                    help="centrage horizontal du sujet (défaut auto = références, sinon 0.50)")
    ap.add_argument("--ancrage", choices=["sol", "centre", "haut"], default="sol",
                    help="ancrage vertical : sol (défaut), centre (suspension/carcasse), haut")
    ap.add_argument("--hauteur-max", type=fraction_ou_auto, default=0.80, metavar="FRACTION",
                    help="hauteur maximale du sujet en fraction du canevas (défaut 0.80)")
    ap.add_argument("--largeur-canevas", type=int, default=None, metavar="PX",
                    help="largeur du canevas 16:9 (défaut : largeur de chaque source)")
    ap.add_argument("--sans-fond", action="store_true",
                    help="ne pas remplacer le fond (échelle/homogénéisation seules)")
    ap.add_argument("--sans-ombre", action="store_true",
                    help="supprimer aussi l'ombre douce au sol (défaut : conservée atténuée)")
    ap.add_argument("--force-ombre", type=float, default=0.55, metavar="0..1",
                    help="force de l'ombre conservée (défaut 0.55)")
    ap.add_argument("--sans-balance", action="store_true",
                    help="pas de balance des blancs sur le fond")
    ap.add_argument("--contraste", type=float, default=1.03,
                    help="contraste doux identique pour toutes (défaut 1.03, pivot 180)")
    ap.add_argument("--luminosite", type=float, default=0.0,
                    help="décalage de luminosité identique pour toutes (défaut 0)")
    ap.add_argument("--seuil-ecart", type=float, default=28.0, metavar="NIVEAUX",
                    help="le fond = pixels au plus N niveaux sous la teinte des bords "
                         "et peu saturés (défaut 28 ; augmenter si la texture survit, "
                         "diminuer si le pelage blanc est rongé)")
    ap.add_argument("--saturation-max", type=float, default=42.0, metavar="NIVEAUX",
                    help="saturation maximale d'un pixel de fond (défaut 42)")
    ap.add_argument("--marge-texture", type=float, default=None, metavar="NIVEAUX",
                    help="dans la silhouette du sujet, les écarts au fond plus petits "
                         "que cette marge sont considérés comme texture et effacés "
                         "(défaut : mesurée sur chaque image, entre 6 et 18 niveaux)")
    ap.add_argument("--qualite-jpg", type=int, default=92,
                    help="qualité JPG de sortie (défaut 92 ; integrer-visuels.py "
                         "recompressera à 80)")
    ap.add_argument("--apercus", action="store_true",
                    help="écrire aussi une planche-contact avant/après dans la sortie "
                         "(avec --appliquer)")
    ap.add_argument("--masques", action="store_true",
                    help="écrire aussi les masques du sujet détectés, pour contrôle "
                         "(avec --appliquer)")
    args = ap.parse_args()

    if args.hauteur_max == "auto":
        sys.exit("--hauteur-max n'accepte pas « auto »")
    if not 0 <= args.force_ombre <= 1:
        sys.exit("--force-ombre doit être entre 0 et 1")

    source = pathlib.Path(args.source)
    if not source.is_dir():
        sys.exit(f"Dossier source introuvable : {source}")
    images = sorted((p for p in source.iterdir()
                     if p.is_file() and p.suffix.lower() in FORMATS),
                    key=tri_naturel)
    if not images:
        sys.exit(f"Aucune image ({', '.join(sorted(FORMATS))}) dans {source}")

    sortie = (pathlib.Path(args.sortie) if args.sortie
              else source.with_name(source.name + "-retouche"))
    if sortie.resolve() == source.resolve():
        sys.exit("La sortie doit être un dossier séparé de la source "
                 "(les originaux ne sont jamais écrasés).")
    if source.resolve() in sortie.resolve().parents:
        sys.exit("La sortie ne doit pas être dans le dossier source "
                 "(integrer-visuels.py la lirait comme des images de séquence).")

    # --- Références : mesures pour fond / sol / centre / échelle auto -----
    chemins_ref = []
    if args.reference:
        for chemin in args.reference:
            p = pathlib.Path(chemin)
            if p.is_dir():
                chemins_ref += sorted(
                    (q for q in p.iterdir()
                     if q.is_file() and q.suffix.lower() in FORMATS),
                    key=tri_naturel)[:6]
            elif p.is_file():
                chemins_ref.append(p)
            else:
                sys.exit(f"Référence introuvable : {p}")
    elif args.references > 0:
        chemins_ref = images[:args.references]

    mesures_ref = [mesurer_reference(p, args) for p in chemins_ref]

    def mediane_ref(cle):
        valeurs = [m[cle] for m in mesures_ref if m[cle] is not None]
        return float(np.median(valeurs)) if valeurs else None

    if args.fond == "blanc":
        fond_cible = (255, 255, 255)
    elif args.fond == "auto":
        fond_ref = [m["fond"] for m in mesures_ref]
        if not fond_ref:
            sys.exit("--fond auto exige des références (--references N ou --reference)")
        fond_cible = tuple(int(round(c)) for c in np.median(fond_ref, axis=0))
    else:
        fond_cible = rgb_de_hex(args.fond)

    echelle = args.echelle
    if echelle == "auto":
        echelle = mediane_ref("largeur")
        if echelle is None:
            sys.exit("--echelle auto : aucun sujet mesurable sur les références")
    sol = args.sol if args.sol != "auto" else (mediane_ref("sol") or 0.72)
    centre = args.centre if args.centre != "auto" else (mediane_ref("centre") or 0.50)

    print(f"{len(images)} visuels dans {source}")
    print(f"Fond cible {hex_de(fond_cible)}"
          + (" (blanc pur)" if fond_cible == (255, 255, 255) else "")
          + f" · échelle cible {echelle:.0%} de la largeur"
          + f" · sol à {sol:.0%} de la hauteur · centre à {centre:.0%}")
    if chemins_ref:
        print(f"Références mesurées : {len(chemins_ref)} "
              f"(sujet médian {mediane_ref('largeur') or 0:.0%}, "
              f"sol {mediane_ref('sol') or 0:.0%}, "
              f"fond {hex_de(np.median([m['fond'] for m in mesures_ref], axis=0))})")
    if args.images:
        print(f"Attention : --images limite le traitement aux positions "
              f"{sorted(args.images)} — sortie partielle.")

    # Refus d'écraser une sortie existante (sauf demande explicite).
    positions = [i for i in range(1, len(images) + 1)
                 if args.images is None or i in args.images]
    if args.appliquer and sortie.is_dir() and not args.ecraser_sortie:
        conflits = [images[i - 1].name for i in positions
                    if (sortie / images[i - 1].name).exists()]
        if conflits:
            sys.exit(f"Sortie déjà présente ({len(conflits)} fichier(s) dans {sortie}, "
                     f"ex. {conflits[0]}). Relancer avec --ecraser-sortie pour la "
                     "remplacer, ou choisir un autre --sortie.")

    lignes = []       # rapport par image
    apercu_paires = []  # (avant, après) réduits pour la planche-contact
    masques_a_ecrire = []

    for i in positions:
        chemin = images[i - 1]
        ligne = {"position": i, "fichier": chemin.name, "traitement": "",
                 "sujet_avant": None, "sujet_apres": None,
                 "fond_avant": "", "texture_avant": None, "fond_apres": "",
                 "sol_avant": None, "sol_apres": None, "alertes": []}
        im, petite = charger_petite(chemin)
        analyse = analyser(petite, args.seuil_ecart, args.saturation_max)
        pw, ph = petite.size
        ligne["fond_avant"] = hex_de(analyse["fond_mesure"])
        ligne["texture_avant"] = analyse["texture"]
        if analyse["bbox"]:
            x0, y0, x1, y1 = analyse["bbox"]
            ligne["sujet_avant"] = (x1 - x0) / pw
            ligne["sol_avant"] = y1 / ph
            bbox_frac = (x0 / pw, y0 / ph, x1 / pw, y1 / ph)
        else:
            bbox_frac = None
        ligne["alertes"] += analyse["alertes"]
        ratio = im.width / im.height
        if abs(ratio - 16 / 9) > 0.03:
            ligne["alertes"].append(f"ratio source {ratio:.2f} ≠ 16:9")

        # Les N premières du dossier sont intouchées (--references 0 pour
        # n'en exempter aucune, par exemple si les références sont externes
        # via --reference et que tout le dossier est à retoucher).
        est_reference = i <= args.references

        if est_reference:
            ligne["traitement"] = "référence (intouchée)"
            ligne["sujet_apres"] = ligne["sujet_avant"]
            ligne["sol_apres"] = ligne["sol_avant"]
            ligne["fond_apres"] = ligne["fond_avant"] + " (inchangé)"
            resultat = None  # copie octet pour octet
        elif analyse["couverture"] < 0.001 or bbox_frac is None:
            # Image quasi blanche (« 61 Le blanc pur ») : pas de sujet à
            # protéger, on la remplace par un fond pur au format canevas.
            ligne["traitement"] = "blanc pur (aucun sujet)"
            ligne["alertes"].append("image quasi blanche : remplacée par le fond "
                                    "cible uni — vérifier que c'est bien l'intention")
            largeur = args.largeur_canevas or im.width
            resultat = Image.new("RGB", (largeur, round(largeur * 9 / 16)),
                                 fond_cible)
            ligne["sujet_apres"] = 0.0
            ligne["fond_apres"] = hex_de(fond_cible)
        else:
            retouchee = retoucher(im, analyse, fond_cible, args)
            if args.sans_echelle or i in args.sans_echelle_pour:
                ligne["traitement"] = "fond seul"
                resultat = retouchee
                ligne["sujet_apres"] = ligne["sujet_avant"]
                ligne["sol_apres"] = ligne["sol_avant"]
            else:
                ligne["traitement"] = "fond + échelle"
                resultat, infos = poser_sur_canevas(
                    retouchee, bbox_frac, fond_cible, args, echelle, sol, centre)
                ligne["sujet_apres"] = infos["largeur_apres"]
                ligne["sol_apres"] = infos["sol_apres"]
                ligne["alertes"] += infos["alertes"]
            # Fond après : mesuré au coin de l'image produite.
            coin = np.asarray(resultat.crop((0, 0, min(40, resultat.width),
                                             min(40, resultat.height))))
            ligne["fond_apres"] = hex_de(np.median(coin.reshape(-1, 3), axis=0))

        lignes.append(ligne)

        if args.apercus:
            avant = im.copy(); avant.thumbnail((480, 480))
            apres = (resultat.copy() if resultat is not None else im.copy())
            apres.thumbnail((480, 480))
            apercu_paires.append((i, chemin.name, avant, apres))
        if args.masques and not est_reference:
            masque_im = Image.fromarray(
                (analyse["masque"] * 255).astype(np.uint8)).convert("RGB")
            fond_im = petite.copy()
            rouge = Image.new("RGB", petite.size, (255, 0, 0))
            superposition = Image.composite(rouge, fond_im,
                                            masque_im.convert("L").point(
                                                lambda v: 110 if v else 0))
            masques_a_ecrire.append((chemin.stem + "-masque.jpg", superposition))

        if args.appliquer:
            sortie.mkdir(parents=True, exist_ok=True)
            destination = sortie / chemin.name
            if resultat is None:
                shutil.copy2(chemin, destination)
            elif destination.suffix.lower() in (".jpg", ".jpeg"):
                resultat.save(destination, "JPEG", quality=args.qualite_jpg,
                              optimize=True)
            elif destination.suffix.lower() == ".webp":
                resultat.save(destination, "WEBP", quality=92, method=6)
            elif destination.suffix.lower() == ".png":
                resultat.save(destination, "PNG", optimize=True)
            else:
                resultat.save(destination.with_suffix(".jpg"), "JPEG",
                              quality=args.qualite_jpg, optimize=True)
                ligne["alertes"].append(
                    f"format {destination.suffix} converti en .jpg")

    # --- Rapport ------------------------------------------------------------
    def pct(v):
        return f"{v:.0%}" if v is not None else "—"

    print(f"\n{'#':>3}  {'fichier':<28} {'traitement':<22} "
          f"{'sujet avant→après':<18} {'fond avant→après':<24} alertes")
    for l in lignes:
        print(f"{l['position']:>3}  {l['fichier'][:28]:<28} {l['traitement']:<22} "
              f"{pct(l['sujet_avant'])} → {pct(l['sujet_apres']):<12} "
              f"{l['fond_avant']} → {l['fond_apres']:<14} "
              + ("; ".join(l["alertes"]) if l["alertes"] else ""))
    nb_alertes = sum(1 for l in lignes if l["alertes"])
    print(f"\n{len(lignes)} images traitées, {nb_alertes} avec alerte(s) à vérifier.")

    if not args.appliquer:
        print("\nSIMULATION (rien n'a été écrit). Pour appliquer :")
        print(f"  python outils/retoucher-visuels.py {args.source} --appliquer")
        print("puis intégrer :")
        print(f"  python outils/integrer-visuels.py {sortie} --appliquer --definitif")
        return

    # Rapport écrit dans la sortie (markdown + csv), planche et masques.
    rapport_md = sortie / "rapport-retouche.md"
    with rapport_md.open("w", encoding="utf-8", newline="") as f:
        f.write("# Rapport de retouche — visuels Flow Chuchote™\n\n")
        f.write(f"Source : `{source}` · fond cible {hex_de(fond_cible)} · "
                f"échelle {echelle:.0%} · sol {sol:.0%} · centre {centre:.0%} · "
                f"références intouchées : {args.references}\n\n")
        f.write("| # | fichier | traitement | sujet avant | sujet après | "
                "fond avant | texture fond | fond après | sol avant | sol après | alertes |\n")
        f.write("|---|---|---|---|---|---|---|---|---|---|---|\n")
        for l in lignes:
            f.write(f"| {l['position']} | {l['fichier']} | {l['traitement']} | "
                    f"{pct(l['sujet_avant'])} | {pct(l['sujet_apres'])} | "
                    f"{l['fond_avant']} | "
                    f"{l['texture_avant']:.0f} niv. | {l['fond_apres']} | "
                    f"{pct(l['sol_avant'])} | {pct(l['sol_apres'])} | "
                    f"{'; '.join(l['alertes'])} |\n")
    with (sortie / "rapport-retouche.csv").open("w", encoding="utf-8",
                                                newline="") as f:
        wcsv = csv.writer(f)
        wcsv.writerow(["position", "fichier", "traitement", "sujet_avant",
                       "sujet_apres", "fond_avant", "texture_fond_niveaux",
                       "fond_apres", "sol_avant", "sol_apres", "alertes"])
        for l in lignes:
            wcsv.writerow([l["position"], l["fichier"], l["traitement"],
                           l["sujet_avant"], l["sujet_apres"], l["fond_avant"],
                           round(l["texture_avant"], 1) if l["texture_avant"] is not None else "",
                           l["fond_apres"], l["sol_avant"], l["sol_apres"],
                           "; ".join(l["alertes"])])

    if args.apercus and apercu_paires:
        cols = 2
        cell_w = max(p[2].width for p in apercu_paires) + 8
        cell_h = max(max(p[2].height, p[3].height) for p in apercu_paires) + 22
        lignes_planche = (len(apercu_paires) + cols - 1) // cols
        planche = Image.new("RGB", (cols * 2 * cell_w, lignes_planche * cell_h),
                            (240, 240, 240))
        dessin = ImageDraw.Draw(planche)
        for idx, (pos, nom, avant, apres) in enumerate(apercu_paires):
            gx = (idx % cols) * 2 * cell_w
            gy = (idx // cols) * cell_h
            planche.paste(avant, (gx + 4, gy + 18))
            planche.paste(apres, (gx + cell_w + 4, gy + 18))
            dessin.text((gx + 4, gy + 4), f"{pos}. {nom}  avant | apres",
                        fill=(20, 20, 20))
        (sortie / "controle").mkdir(exist_ok=True)
        planche.save(sortie / "controle" / "planche-contact.jpg", quality=85)
        print(f"Planche-contact avant/après : {sortie / 'controle' / 'planche-contact.jpg'}")

    if args.masques and masques_a_ecrire:
        dossier_masques = sortie / "controle" / "masques"
        dossier_masques.mkdir(parents=True, exist_ok=True)
        for nom, im_masque in masques_a_ecrire:
            im_masque.save(dossier_masques / nom, quality=85)
        print(f"Masques de contrôle : {dossier_masques} "
              "(à retirer avant intégration si integrer-visuels.py "
              "devait lire ce dossier — il ne lit que la racine, donc sans risque)")

    print(f"\n{len(lignes)} images écrites dans {sortie}")
    print(f"Rapport : {rapport_md}")
    print("Étape suivante (simulation d'abord, puis --appliquer) :")
    print(f"  python outils/integrer-visuels.py {sortie}")
    print(f"  python outils/integrer-visuels.py {sortie} --appliquer --definitif")


if __name__ == "__main__":
    main()
