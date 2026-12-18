"""Comprendre ce qui est vendu, avec la preuve de chaque information.

Le titre, la description (page de l'annonce) et l'état Vinted sont lus
ensemble. Pour chaque information on garde la PREUVE : l'extrait de texte qui
la justifie et sa source (titre, description, état Vinted, photos).

Fonctionnement — trois états bien distincts, plus « inconnu » :
    TESTE_OK   « testé, fonctionne », « werkt perfect »…
    NON_TESTE  « non testé », « vendu en l'état », « niet getest »…
    HS         « ne s'allume pas », « hs », « kapot »…
Si le texte se contredit (ou contredit l'état Vinted / les photos), le doute
est signalé au lieu de choisir au hasard.

Type d'annonce — seules des annonces du même type sont comparables :
    COMPLET, CONSOLE_SEULE, ACCESSOIRE, BOITE_VIDE, LOT, POUR_PIECES
"""
from __future__ import annotations

import re
import unicodedata

TESTE_OK, NON_TESTE, HS, INCONNU = "teste_ok", "non_teste", "hs", "inconnu"
COMPLET, CONSOLE_SEULE, ACCESSOIRE, BOITE_VIDE, LOT, POUR_PIECES = (
    "complet", "console_seule", "accessoire", "boite_vide", "lot", "pour_pieces")
TYPE_LABELS = {
    COMPLET: "Complet", CONSOLE_SEULE: "Console seule", ACCESSOIRE: "Accessoire seul",
    BOITE_VIDE: "Boîte vide", LOT: "Lot", POUR_PIECES: "Pour pièces / HS",
}
STATE_LABELS = {TESTE_OK: "Testé, fonctionne", NON_TESTE: "Non testé",
                HS: "Ne fonctionne pas", INCONNU: "Fonctionnement non précisé"}

WORKING = (
    "teste fonctionne", "testee fonctionne", "teste et fonctionne", "teste et fonctionnel",
    "testee et fonctionnelle", "fonctionne parfaitement", "fonctionne tres bien",
    "fonctionne nickel", "fonctionne tres bien", "fonctionne bien", "fonctionne",
    "parfait etat de fonctionnement", "en etat de marche", "parfaitement fonctionnel",
    "parfaitement fonctionnelle", "100 fonctionnel", "100 fonctionnelle", "fonctionnel",
    "fonctionnelle", "marche parfaitement", "marche tres bien", "werkt perfect",
    "werkt prima", "werkt goed", "werkt nog", "werkt", "getest", "volledig werkend",
    "fully working", "tested working", "works perfectly", "working", "funziona perfettamente",
    "funziona", "funciona perfectamente", "funciona", "funktioniert",
)
UNTESTED = (
    "non teste", "non testee", "pas teste", "pas testee", "jamais teste", "non verifie",
    "vendu en l etat", "vendue en l etat", "en l etat", "sans garantie",
    "niet getest", "ongetest", "untested", "not tested", "sold as is", "non testato",
    "sin probar", "ungetestet",
)
BROKEN = (
    "ne s allume pas", "ne s allume plus", "ne fonctionne pas", "ne fonctionne plus",
    "fonctionne pas", "fonctionne plus", "non fonctionnel", "non fonctionnelle",
    "ne marche pas", "ne marche plus", "marche pas", "en panne", "panne", "hs", "hors service",
    "defectueux", "defectueuse", "pour pieces", "pour piece", "a reparer", "casse", "cassee",
    "kapot", "defect", "defecte", "werkt niet", "werkt niet meer", "doet het niet",
    "voor onderdelen", "broken", "not working", "for parts", "faulty", "non funziona",
    "non funzionante", "no funciona", "defekt",
)
NEGATIONS = {"ne", "n", "non", "pas", "plus", "jamais", "niet", "not", "no", "geen", "nicht"}
EMPTY_BOX = ("boite vide", "boite seule", "juste la boite", "empty box", "box only",
             "lege doos", "alleen doos", "caja vacia", "solo caja", "scatola vuota",
             "sans console", "sans le jeu", "sans jeu", "pas de console")
ALONE = ("console seule", "seule", "seul", "sans manette", "sans manettes", "sans joycon",
         "sans joy con", "sans joycons", "sans dock", "sans chargeur", "sans cable",
         "zonder controller", "zonder dock", "zonder lader", "only console", "console only")
ACCESSORY_START = ("dock", "manette", "manettes", "chargeur", "cable", "coque", "housse",
                   "etui", "joy con", "joycon", "joycons", "support", "station", "controller",
                   "skin", "sacoche", "pochette", "protection", "verre", "boitier")
ACCESSORIES = {
    "manette": ("manette", "manettes", "controller", "controllers", "dualsense", "joycon",
                "joy con", "joycons", "pro controller"),
    "dock": ("dock", "station d accueil"),
    "chargeur": ("chargeur", "alimentation", "adaptateur secteur", "oplader", "lader"),
    "câble HDMI": ("hdmi",),
    "boîte": ("boite", "boite d origine", "emballage", "doos", "box"),
    "notice": ("notice", "manuel"),
    "jeux": ("jeu", "jeux", "game", "games", "spel", "spellen", "giochi", "juegos"),
}
WITH = ("avec", "+", "et", "inclus", "incluse", "fourni", "fournie", "met", "with",
        "con", "mit", "plus")
# Plusieurs exemplaires du PRODUIT ; « + 2 jeux » ou « 2 manettes » sont des
# accessoires inclus, pas un lot.
LOT_RE = re.compile(r"\b(?:lot\s+de\s+(\d{1,2})|(\d{1,2})\s*x\b|x\s*(\d{1,2})\b|(\d{1,2})\s+(?:consoles|stuks))")
CONDITION_GOOD = ("neuf", "tres bon etat", "comme neuf")


def plain(value) -> str:
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    text = text.replace("'", " ").replace("’", " ").replace("+", " + ")
    return " ".join(re.findall(r"[a-z0-9+]+", text))


def _find(text, phrases, negatable=False):
    """Première expression trouvée (mot entier) : (expression, position) ou None.
    ``negatable`` : « non fonctionnel » ne compte pas comme « fonctionnel »."""
    padded = f" {text} "
    best = None
    for phrase in phrases:
        target = f" {plain(phrase)} "
        start = padded.find(target)
        while start >= 0:
            before = padded[:start].split()[-2:]
            if not (negatable and NEGATIONS.intersection(before)):
                if best is None or start < best[1]:
                    best = (phrase, start)
                break
            start = padded.find(target, start + 1)
    return best


def _evidence(text, position, phrase, source, width=45):
    start = max(0, position - width)
    end = min(len(text), position + len(plain(phrase)) + width)
    snippet = text[start:end].strip()
    return {"extrait": ("…" if start else "") + snippet + ("…" if end < len(text) else ""),
            "source": source}


def _fact(value, evidence=None):
    return {"valeur": value, "preuves": [evidence] if evidence else []}


def _sources(title, description):
    out = [("titre", plain(title))]
    if description:
        out.append(("description", plain(description)))
    return out


def functioning(title, description=""):
    """Renvoie (état, preuves, doutes)."""
    found = {}
    for source, text in _sources(title, description):
        for state, phrases, negatable in ((HS, BROKEN, False), (NON_TESTE, UNTESTED, False),
                                          (TESTE_OK, WORKING, True)):
            hit = _find(text, phrases, negatable)
            if hit:
                found.setdefault(state, []).append(_evidence(text, hit[1], hit[0], source))
    doubts = []
    if HS in found and TESTE_OK in found:
        doubts.append("Le texte dit à la fois que ça fonctionne et que c'est en panne : "
                      f"« {found[TESTE_OK][0]['extrait']} » / « {found[HS][0]['extrait']} »")
        return INCONNU, found[HS] + found[TESTE_OK], doubts
    for state in (HS, NON_TESTE, TESTE_OK):
        if state in found:
            return state, found[state], doubts
    return INCONNU, [], doubts


def quantity(title):
    match = LOT_RE.search(plain(title))
    if not match:
        return 1, None
    number = next(int(g) for g in match.groups() if g)
    return max(1, number), {"extrait": plain(title), "source": "titre"}


def accessories(title, description=""):
    """Accessoires annoncés comme INCLUS (« avec », « + », « inclus »…)."""
    found = []
    for source, text in _sources(title, description):
        words = text.split()
        for name, terms in ACCESSORIES.items():
            if any(a["valeur"] == name for a in found):
                continue
            for term in terms:
                hit = _find(text, [term])
                if not hit:
                    continue
                index = len(text[:hit[1]].split())
                window = words[max(0, index - 4):index]
                # « sans dock avec manette » : la négation ne vaut que juste avant.
                negated = {"sans", "zonder", "without", "pas", "geen"}.intersection(
                    words[max(0, index - 2):index])
                if negated:
                    continue
                if WITH_SET.intersection(window) or source == "description":
                    found.append({"valeur": name, "preuves": [_evidence(text, hit[1], term, source)]})
                    break
    return found


WITH_SET = set(WITH)


def listing_type(title, description="", state=INCONNU, qty=1):
    """Type d'annonce (groupe de comparaison) et sa preuve."""
    for source, text in _sources(title, description):
        hit = _find(text, EMPTY_BOX)
        if hit:
            return BOITE_VIDE, _evidence(text, hit[1], hit[0], source)
    title_plain = plain(title)
    if state == HS:
        return POUR_PIECES, None
    for start in ACCESSORY_START:
        if title_plain.startswith(plain(start) + " ") or title_plain == plain(start):
            return ACCESSOIRE, {"extrait": title_plain[:60], "source": "titre"}
    if qty > 1:
        return LOT, {"extrait": title_plain[:60], "source": "titre"}
    for source, text in _sources(title, description):
        hit = _find(text, ALONE)
        if hit:
            return CONSOLE_SEULE, _evidence(text, hit[1], hit[0], source)
    return COMPLET, None


def analyse(title, description="", vinted_condition=None, nb_photos=None,
            product=None, photo_condition=None, photo_risk=""):
    """Analyse complète d'une annonce. Toutes les clés sont présentes ; les
    preuves disent d'où vient chaque information."""
    state, state_evidence, doubts = functioning(title, description)
    qty, qty_evidence = quantity(title)
    kind, kind_evidence = listing_type(title, description, state, qty)
    included = accessories(title, description)

    condition = plain(vinted_condition)
    if vinted_condition and state == HS and any(good in condition for good in CONDITION_GOOD):
        doubts.append(f"État Vinted « {vinted_condition} » mais le texte indique une panne.")
    damaged_photo = str(photo_condition or "").lower() in {"damaged", "broken", "endommage", "abime"}
    if damaged_photo and (state == TESTE_OK or any(good in condition for good in CONDITION_GOOD)):
        doubts.append("Les photos semblent montrer un produit abîmé alors que le texte "
                      "ou l'état Vinted dit le contraire.")

    strength = 0.3
    strength += 0.2 if product else 0.0
    strength += {TESTE_OK: 0.2, NON_TESTE: -0.2, HS: 0.0, INCONNU: 0.0}[state]
    strength += 0.1 if description else 0.0
    strength += 0.1 if (nb_photos or 0) >= 3 else (-0.1 if nb_photos == 1 else 0.0)
    strength += 0.1 if vinted_condition and "satisfaisant" not in condition else 0.0
    strength -= 0.3 * len(doubts)
    if photo_risk:
        strength -= 0.1

    return {
        "produit": _fact(product),
        "quantite": {"valeur": qty, "preuves": [qty_evidence] if qty_evidence else []},
        "type": {"valeur": kind, "libelle": TYPE_LABELS[kind],
                 "preuves": [kind_evidence] if kind_evidence else []},
        "fonctionnement": {"valeur": state, "libelle": STATE_LABELS[state], "preuves": state_evidence},
        "etat": {"valeur": vinted_condition,
                 "preuves": [{"extrait": vinted_condition, "source": "état Vinted"}] if vinted_condition else []},
        "accessoires": included,
        "photos": {"valeur": nb_photos, "preuves": []},
        "doutes": doubts,
        "description_lue": bool(description),
        "solidite": round(max(0.0, min(1.0, strength)), 2),
    }


def comparable_group(title, product=None):
    """Clé de comparaison : même produit ET même type d'annonce."""
    state, _, _ = functioning(title)
    qty, _ = quantity(title)
    kind, _ = listing_type(title, "", state, qty)
    return f"{product or '?'}|{kind}"


def estimated_resale_days(speed=None, demand_score=None):
    """Délai de revente estimé : ventes CONFIRMÉES si assez nombreuses,
    sinon la demande du catalogue (5 = très demandé)."""
    if speed and speed.get("sold", 0) >= 3 and speed.get("median_minutes"):
        return round(max(0.1, speed["median_minutes"] / 1440), 1)
    return {5: 3.0, 4: 7.0, 3: 14.0}.get(int(demand_score or 0), 21.0)


def opportunity_value(margin, solidity, resale_days):
    """Classement : marge prudente × solidité des preuves, freinée par le délai
    de revente (une semaine de délai divise la valeur par deux)."""
    if margin is None:
        return 0.0
    return round(float(margin) * float(solidity) / (1 + float(resale_days) / 7), 2)
