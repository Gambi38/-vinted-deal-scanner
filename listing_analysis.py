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
             "boite sans console", "boite sans jeu", "boitier sans jeu")
ALONE = ("console seule", "seule", "seul", "sans manette", "sans manettes", "sans joycon",
         "sans joy con", "sans joycons", "sans dock", "sans chargeur", "sans cable",
         "zonder controller", "zonder dock", "zonder lader", "only console", "console only")
ACCESSORY_START = ("dock", "manette", "manettes", "chargeur", "cable", "coque", "housse",
                   "etui", "joy con", "joycon", "joycons", "support", "station", "controller",
                   "skin", "sacoche", "pochette", "protection", "verre", "boitier",
                   "gamepad", "game pad", "dual sense", "dualsense", "oplader",
                   "lader", "hoesje", "cover", "case", "funda", "ladegerat",
                   "adapter", "adaptateur", "houder", "batterie", "battery", "batterij", "akku")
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
LOT_RE = re.compile(
    r"\b(?:lot(?: de)? (\d{1,2})|(\d{1,2})\s*x\b|x\s*(\d{1,2})\b|"
    r"(\d{1,2})\s+(?:consoles|konsole[n]?|stuks))"
)
LOT_CUE_RE = re.compile(r"\b(?:lot|pack|bundle|lote|paket|partij)\b")
COMPLEMENT_PREFIX_RE = re.compile(
    r"^(?:(?:lot(?: de)?|pack(?: de)?|bundle(?: of)?|vend|vends|vente de|uniquement|only|alleen)"
    r"\s+(?:\d{1,2}\s*(?:x\s+)?)?|\d{1,2}x\s+)"
)
ACCESSORY_ONLY_WORDS = {"seul", "seule", "seuls", "seules", "uniquement",
                        "only", "alleen", "enkel"}
NEGATED_INCLUSION = {"sans", "zonder", "without", "pas", "geen", "ohne", "sin"}
ABSENT_PRODUCT = ("sans console", "pas de console", "console non incluse",
                  "console non fournie", "no console", "console not included",
                  "zonder console", "geen console inbegrepen")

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
    """Préciser le nombre d'articles seulement si le titre le justifie."""
    text = plain(title)
    match = LOT_RE.search(text)
    if not match:
        # A bundle without a count is not evidence that there is exactly one
        # unit; distinguish it from a normal non-bundle listing.
        return (None, None) if LOT_CUE_RE.search(text) else (1, None)
    if not match.group(1) and re.match(
            r"\s+(?:jeux?|games?|manettes?|controllers?|cables?|chargeurs?)\b",
            text[match.end():]):
        # "Xbox Series X 2 manettes" does not announce two consoles.
        return 1, None
    number = next(int(g) for g in match.groups() if g)
    return max(1, number), {"extrait": text, "source": "titre"}


def accessory_subject(title):
    """Un accessoire vendu, pas simplement mentionné avec l'appareil."""
    text = plain(title)
    leading = COMPLEMENT_PREFIX_RE.sub("", text)
    words = text.split()
    for start in ACCESSORY_START:
        for subject in (text, leading):
            if subject == start or subject.startswith(start + " "):
                # "Manette et console Switch" lists both items; "pour
                # console Switch", on the other hand, is just compatibility.
                if re.search(r"(?:\b(?:et|and|en)\b|\+)\s+(?:une\s+|de\s+)?console\b", subject):
                    continue
                return start
        tok = start.split()
        for i in range(len(words) - len(tok)):
            after = i + len(tok)
            if (words[i:after] == tok and words[after] in ACCESSORY_ONLY_WORDS
                    and not NEGATED_INCLUSION.intersection(words[max(0, i - 2):i])):
                return start
    return None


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
                tail = words[index + len(plain(term).split()):]
                if negated or (tail and tail[0] in {"non", "niet", "not", "separement", "separately"}):
                    continue
                # "Compatible avec dock" and "dock vendu séparément" do not
                # promise an included accessory.
                if set(window).intersection({"compatible", "compatibel", "kompatibel"}):
                    continue
                if len(tail) >= 2 and tail[0] in {"vendu", "vendue", "sold"} \
                        and tail[1] in {"separement", "separately", "apart"}:
                    continue
                if WITH_SET.intersection(window) or (
                        tail and tail[0] in {"inclus", "incluse", "fournie", "fourni",
                                             "included", "inbegrepen"}):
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
    if accessory_subject(title):
        return ACCESSOIRE, {"extrait": title_plain[:60], "source": "titre"}
    for source, text in _sources(title, description):
        absence = _find(text, ABSENT_PRODUCT)
        if absence and any(_find(text, (part,)) for part in ACCESSORY_START):
            return ACCESSOIRE, _evidence(text, absence[1], absence[0], source)
    if state == HS:
        return POUR_PIECES, None
    if qty is None or qty > 1:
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
    if kind == LOT and qty is None:
        doubts.append("Lot annoncé sans quantité précise : vérifier son contenu.")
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
