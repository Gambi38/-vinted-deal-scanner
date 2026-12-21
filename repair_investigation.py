"""Pure, conservative intake for explicitly faulty whole devices.

Use only when classifying a user-supplied listing or an already-read listing.
This module reads no files and performs no network, valuation or model lookup.
"""
from __future__ import annotations

import re
import unicodedata


def _plain(value):
    text = unicodedata.normalize("NFKD", str(value or "")).casefold()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", "".join(
        c for c in text if not unicodedata.combining(c))).split())


def _words(pattern):
    return re.compile(r"\b(?:" + pattern + r")\b")


FAMILIES = (
    ("mac", _words(r"macbook|imac|mac mini|mac studio|mac pro")),
    ("console", _words(r"console|spelcomputer|game console|nintendo switch|switch lite|switch oled|wii u|wiiu|nintendo ds(?: lite|i)?|ds lite|playstation|ps[345]|xbox|steam deck|rog ally")),
    ("pc", _words(r"ordinateur(?: portable)?|pc portable|laptop|notebook|thinkpad|latitude|elitebook|probook|zenbook|vivobook|rog strix|zephyrus|ideapad|pavilion")),
    ("photo", _words(r"appareil photo|camera|action ?cam|fototoestel|fotocamera|gopro|osmo (?:action|pocket)|canon eos|lumix|nikon")),
    ("audio", _words(r"microphone|microfoon|micro usb|casque audio|headphones|koptelefoon|shure mv[67]|beyerdynamic fox|enceinte bluetooth|denon|marantz|amplificateur|ampli|receiver|versterker")),
    ("sewing", _words(r"machine a coudre|surjeteuse|brodeuse|naaimachine|overlockmachine|borduurmachine|sewing machine|serger|embroidery machine")),
    ("instrument", _words(r"instrument de musique|guitare|gitaar|guitar|piano|synthetiseur|synthesizer|violon|viool|violin|batterie electronique|elektronisch drumstel|electronic drum kit|accordeon|accordion")),
    ("appliance", _words(r"lave linge|machine a laver|lave vaisselle|refrigerateur|frigo|congelateur|seche linge|four electrique|micro ondes|plaque induction|wasmachine|vaatwasser|koelkast|diepvries|droogkast|wasdroger|magnetron|inductiekookplaat|washer|washing machine|dishwasher|fridge|refrigerator|freezer|tumble dryer|microwave|induction hob")),
    ("electric_bike", _words(r"velo electrique|vae|fiets met trapondersteuning|elektrische fiets|e bike|ebike|electric (?:bicycle|bike)|speed pedelec")),
    ("garden_tool", _words(r"tondeuse a gazon|tondeuse(?! a cheveux| a barbe)|robot tondeuse|taille haie|tronconneuse|debroussailleuse|souffleur de feuilles|grasmaaier|robotmaaier|heggenschaar|kettingzaag|bosmaaier|bladblazer|lawn ?mower|citymower|hedge trimmer|chainsaw|brush cutter|leaf blower")),
    ("printer_3d", _words(r"imprimante 3d|3d printer")),
    ("network", _words(r"routeur|router|modem|point d acces wifi|wifi access point|netwerkswitch|netwerkschakelaar|switch reseau|switch ethernet|ethernet switch|network switch|repeteur wifi|wifi repeater|mesh wifi")),
    ("other", _words(r"telephone|smartphone|iphone|ipad|tablet(?:te)?|samsung galaxy|gsm|appareil electronique|aspirateur robot|robot aspirateur|robotstofzuiger|robot vacuum|aspirateur|stofzuiger|vacuum cleaner|visseuse|perceuse|boormachine|schroefmachine|power drill|cordless drill|projecteur|beamer|projector|machine a cafe|machine espresso|cafetiere|koffiemachine|koffiezetapparaat|coffee machine|coffee maker|espresso machine|magnifica evo")),
)
WHOLE_ITEM = _words(
    r"(?:(?:appareil|ordinateur|produit|equipement|materiel|machine|unite|robot|outil) "
    r"(?:est )?(?:vendu[e]? )?(?:complet[e]?|entier[e]?)(?! (?:non|pas) inclu))|"
    r"(?:appareil|ordinateur|machine|unite) vendu[e]? dans son integralite|"
    r"(?:whole|complete|entire) (?:device|unit|machine|appliance)|"
    r"(?:volledig|compleet|hele) (?:toestel|apparaat|machine)|"
    r"(?:toestel|apparaat|machine) (?:is )?(?:compleet|volledig)(?! (?:is )?niet)|"
    r"(?:device|unit|machine|appliance) (?:is )?included in full"
)

PARTS = (
    r"ecrans?|dalles?|lcd|schermen?|displays?|coques?|shells?|covers?|hoesjes?|"
    r"batteries?(?! electronique)|batterijen?|accus?|chargeurs?|chargers?|laders?|opladers?|"
    r"adaptateurs?|adapters?|cables?|kabels?|boites?|emballages?|empty box|lege doos|"
    r"charniere[s]?|hinges?|scharnieren?|stylets?|stylus|"
    r"docks?|manettes?|controllers?|gamepads?|joy cons?|joycons?|ventilateurs?|"
    r"fans?|ventilators?|claviers?|keyboards?|toetsenborden?|objectifs?|lenses|"
    r"carte mere|motherboard|moederbord|pieces? de rechange|onderdeel|"
    r"pneus?|pedales?|pedalen|pedals?|roues?|wheels?|wielen|"
    r"courroies?|drive belts?|riemen|pompes?|pumps?|pompen|moteurs?|motors?|motoren|"
    r"chaines?|kettingen|saw chains?|lames?|blades?|messen|cordes?|snaren|"
    r"buses?|nozzles?|print ?heads?|tetes? d impression|printkoppen?|hotends?|spare parts?|onderdelen|pieces? detachees?"
)
PART_HEAD = re.compile(
    r"^(?:(?:le|la|les|un|une|de|het|een|the|an?)\s+)?(?:(?:lot(?: de)?|pack(?: de)?|bundle(?: of)?|vend|vends|vente de)"
    r"\s+(?:\d{1,2}\s+)?)?(?:" + PARTS + r")\b"
)
PART_ALONE = _words(
    r"boite vide|empty box|lege doos|(?:juste|uniquement|enkel|alleen|only)\s+(?:le |la |les |de |the )?(?:"
    + PARTS + r")|(?:" + PARTS + r")\s+(?:seule?s?|uniquement|only|enkel|alleen)"
)
INCLUDED_PACKAGING = _words(
    r"(?:boite vide|empty box|lege doos)(?: d origine| originale| original| origineel)?"
    r" (?:incluse?|fournie?|included|meegeleverd)|(?:avec|with|met) (?:la |the |de )?"
    r"(?:boite vide|empty box|lege doos)"
)
MISSING_ACCESSORY = _words(
    r"(?:sans|missing|zonder) (?:le |la |de |the )?(?:chargeur|stylet|charger|stylus|oplader|lader)|"
    r"(?:chargeur|stylet|charger|stylus|oplader|lader)(?: et stylet| and stylus)? "
    r"(?:manquant[s]?|absent[s]?|non (?:fourni[s]?|inclus)|missing|not included|ontbreekt)"
)
COMPATIBILITY = _words(
    r"(?:pieces? detachees?|onderdelen|spare parts?|ecrans?|dalles?|displays?|batteries?|"
    r"chargeurs?|laders?|manettes?|controllers?|docks?|coques?)\s+(?:pour|voor|for|compatible)"
)
SERVICE_OFFER = _words(r"service(?: de)? (?:reparation|depannage)|repair service|reparatieservice|repare (?:votre|vos)")
LOT = _words(r"lot de [2-9][0-9]?|bundle of [2-9][0-9]?|partij van [2-9][0-9]?")
BROKEN_FOR_PARTS = _words(
    r"pour pieces|voor onderdelen|for parts|parts only|for parts or repair"
)
NEGATION = re.compile(
    r"(?:\b(?:pas de|aucun|aucune|sans|geen|zonder|no|without|not|niet)"
    r"(?: (?:de|d|l|le|la|het|any|een))?)$"
)

# Patterns are deliberately explicit; blanket claims like "broken" stay
# unspecified and never become a detected component.
FAULT_PATTERNS = (
    ("display_physical", "Écran physiquement endommagé", _words(
        r"(?:ecran|vitre|dalle|lcd|screen|display|scherm)\s+(?:est\s+|is\s+)?(?:fissure[e]?|casse[e]?|brise[e]?|cracked|shattered|gebarsten|gebroken)|"
        r"(?:cracked|shattered|gebarsten|gebroken)\s+(?:screen|display|scherm)")),
    ("missing_storage", "Stockage déclaré absent", _words(
        r"sans ssd|ssd (?:manquant|retire|removed|missing|ontbreekt)|(?:no|missing) ssd|zonder ssd")),
    ("battery_degraded", "Batterie déclarée usée", _words(
        r"batterie (?:usee|faible|ne tient plus|tient plus)|batterij versleten|accu versleten|(?:worn|weak) battery|poor battery life")),
    ("battery_missing", "Batterie déclarée absente", _words(
        r"sans batterie|batterie manquante|zonder (?:batterij|accu)|(?:accu|batterij) ontbreekt|missing battery|no battery included")),
    ("physical_keys", "Touches physiquement endommagées", _words(
        r"touches manquantes|clavier casse|toetsen ontbreken|toetsenbord gebroken|missing keys|broken keys")),
    ("reader", "Lecture de support en panne", _words(
        r"(?:ne lit plus|ne lit pas|leest geen|does not read|won t read)\s+(?:les |de |any )?(?:cartouches|cartouche|cartridges?|discs?|disques|schijven|gamekaarten|game cards)|"
        r"(?:lecteur(?: de)?(?: cartouches?| disques?)?|game card reader|cartridge reader|disc drive|gamekaartlezer)\s+(?:hs|defect(?:ueux)?|faulty|kapot)")),
    ("stick_drift", "Dérive du joystick", _words(
        r"stick drift|joystick drift|derive (?:du )?joystick|stick wijkt af")),
    ("display_signal", "Affichage absent, cause non établie", _words(
        r"ecran noir|aucun signal|pas d image|black screen|no signal|zwart scherm|geen beeld")),
    ("hinge", "Charnière endommagée", _words(
        r"(?:charniere|hinge|scharnier) (?:est |is )?(?:cassee?|fissuree?|abimee?|endommagee?|broken|damaged|cracked|kapot|gebroken)|"
        r"(?:broken|damaged|cracked) hinge")),
    ("intermittent_failure", "Panne intermittente signalée", _words(
        r"(?:s eteint|s arrete) (?:tout(?:e)? seul(?:e)?|parfois|de temps en temps|par intermittence|sans raison)|"
        r"(?:parfois|de temps en temps) (?:elle |il |la console )?(?:s eteint|s arrete|ne s allume pas|ne demarre pas)|"
        r"panne intermittente|(?:sometimes|occasionally) (?:shuts off|turns off|fails to start)|"
        r"(?:shuts off|turns off) (?:randomly|by itself)|valt soms uit")),
    ("charging", "Problème de charge signalé", _words(
        r"ne charge (?:pas|plus)|ne se charge (?:pas|plus)|probleme de charge|laadt niet(?: meer)?|won t charge|does not charge|not charging|charging issue")),
    ("power", "Ne s'allume pas", _words(
        r"ne s allume (?:pas|plus)|plus aucun signe de vie|geen levensteken|gaat niet aan|start niet op|won t turn on|won t power on|no power(?! issues?\b)|does not turn on")),
    ("chuck", "Mandrin bloqué", _words(
        r"mandrin (?:bloque|coince|grippe)|boorkop (?:zit )?vast|chuck (?:is )?(?:stuck|jammed)")),
    ("heating", "Ne chauffe plus", _words(
        r"ne chauffe (?:pas|plus)|verwarmt niet(?: meer)?|wordt niet warm|does not heat|no heat(?! issues?\b)|not heating|won t heat")),
    ("audio_output", "Son absent en sortie", _words(
        r"pas de son|aucun son|absence de son|geen geluid|no sound(?! issues?\b)|no audio(?! issues?\b)|no audio output|no sound output")),
    ("pump", "Pompe signalée inactive", _words(
        r"pompe (?:ne demarre (?:pas|plus)|ne fonctionne (?:pas|plus)|inactive|hs)|"
        r"pomp (?:start niet|werkt niet)|pump (?:does not start|won t start|not working|faulty)")),
    ("motor_not_starting", "Moteur ne démarre pas, cause non établie", _words(
        r"(?:moteur|motor) (?:ne demarre (?:pas|plus)|ne tourne (?:pas|plus)|start niet(?: meer)?|draait niet(?: meer)?|does not start|won t start|does not spin)")),
    ("internal_water_path", "Écoulement anormal dans un bac signalé", _words(
        r"(?:eau (?:s ecoule|finit|coule|part|arrive) dans|water (?:flows|ends up) (?:into|in)|water (?:loopt|komt) in)"
        r" (?:le |la |les |de |het |the )?(?:bac (?:a marc|d egouttage)|recuperateur|drip tray|grounds container|lekbak|koffiedikbak)")),
    ("water", "Liquide ou oxydation signalé", _words(
        r"tomb[eé] dans l eau|contact avec (?:de )?l eau|inonde|inondee|oxyde|oxydation|liquid damage|water damage|waterschade|vloeistofschade|in het water gevallen")),
    ("battery_swollen", "Batterie gonflée signalée", _words(
        r"batterie gonflee|accu opgezwollen|opgezwollen batterij|swollen battery")),
    ("board", "Carte électronique signalée HS", _words(
        r"(?:carte mere|motherboard|logic board|moederbord)\s+(?:hs|defect(?:ueux)?|kapot|dead|faulty)")),
    ("lock", "Verrouillage signalé", _words(
        r"icloud bloque|bloque icloud|verrouille icloud|icloud locked|activation lock(?: active)?|mdm bloque|mdm lock(?:ed)?|activation lock actief")),
    ("connection", "Connexion signalée indisponible", _words(
        r"(?:wifi|ethernet) (?:ne fonctionne (?:pas|plus)|werkt niet|does not work)|"
        r"(?:ne se connecte (?:pas|plus)|verbindt niet|won t connect|does not connect)")),
    ("leak", "Fuite signalée, origine non confirmée", _words(
        r"fuit (?:de l eau|au niveau|par)|fuite d eau|lekt water|waterlek|leaks water|water leak")),
    ("movement", "Mouvement bloqué ou absent", _words(
        r"(?:tambour|aiguille|axe|chariot|drum|needle|carriage|trommel|naald) "
        r"(?:ne tourne plus|ne bouge (?:pas|plus)|bloque[e]?|zit vast|draait niet|stuck|jammed|does not move)")),
    ("safety_hazard", "Danger explicite signalé", _words(
        r"fuite de gaz|sent le gaz|gaz qui fuit|gaslek|gaslucht|gas leak|smells of gas|"
        r"choc electrique|donne des decharges|elektrische schok|electric shock|"
        r"prend feu|a pris feu|in brand gevlogen|caught fire|smokes when powered|"
        r"fume quand|degage de la fumee|rookt bij|fils? secteur denude[s]?")),
    ("generic_defect", "Défaut déclaré, non localisé", _words(
        r"ne fonctionne (?:pas|plus)|werkt niet(?: meer)?|does not work|not working|"
        r"non fonctionnel(?:le)?|hors service|a reparer|defectueux|defectueuse|kapot|defect|broken|faulty|hs")),
)
UNTESTED = _words(r"non teste[e]?|pas teste[e]?|niet getest|ongetest|untested|not tested|sold as is|vendu en l etat")
WORKING = _words(r"fonctionne parfaitement|werkt perfect|fully working|works perfectly")
HARD = frozenset({"display_signal", "charging", "power", "water", "battery_swollen", "board", "lock", "heating", "audio_output", "pump", "intermittent_failure"})
SAFETY_BLOCKED = frozenset({"water", "battery_swollen", "safety_hazard"})
FIELD_LIMIT = 8000
SPLIT = re.compile(r"[.!?;\n]+")
CHECKS = {
    "display_physical": "Vérifier l'image externe si disponible et demander une photo nette de l'écran fissuré et de l'étiquette modèle.",
    "missing_storage": "Demander une vidéo du BIOS/menu de démarrage et le type exact de stockage manquant; vérifier absence de verrouillage.",
    "battery_degraded": "Demander un rapport batterie et une vidéo sur secteur; vérifier la référence de la batterie.",
    "battery_missing": "Demander une vidéo de fonctionnement avec une batterie compatible connue, sans présumer l'état du circuit de charge.",
    "physical_keys": "Demander un test touche par touche; distinguer une touche manquante d'un clavier ou connecteur défaillant.",
    "reader": "Demander le test de deux supports en état connu et confirmer l'existence d'une pièce remplaçable sans soudure.",
    "stick_drift": "Demander une vidéo de l'écran de calibration et vérifier si la dérive affecte le stick vendu avec l'appareil.",
    "display_signal": "Demander les tests déjà effectués et un diagnostic de la source du défaut avant achat.",
    "hinge": "Demander une photo de la charnière et vérifier si l'écran et sa nappe fonctionnent sans forcer l'ouverture.",
    "intermittent_failure": "Demander les circonstances et le diagnostic existant ; une démonstration courte ne suffit pas à écarter la panne.",
    "charging": "Demander les résultats des essais déjà réalisés avec alimentation et câble connus; panne non localisée.",
    "power": "Exiger un diagnostic existant avant achat; appareil hors tension, risque de panne non localisée.",
    "chuck": "Demander une vidéo du blocage et le modèle exact; ne pas présumer que seul le mandrin est en cause.",
    "heating": "Demander au vendeur les voyants et tests existants; ne pas supposer que la résistance seule est défaillante.",
    "audio_output": "Demander les entrées/sorties testées et les réglages utilisés; cause du silence non établie.",
    "pump": "Demander les symptômes, voyants et tests déjà faits; vérifier que le défaut ne vient pas d'une alimentation ou d'une obstruction.",
    "motor_not_starting": "Faire confirmer l’état de l’alimentation ou de la batterie et demander le diagnostic existant : le moteur n’est pas nécessairement en cause.",
    "internal_water_path": "Demander à quel moment l’eau arrive dans ce bac et si du café sort ; ne pas supposer que la pompe ou le tuyau est la cause.",
    "water": "Ne pas mettre sous tension; demander photos et diagnostic existant avant toute décision.",
    "battery_swollen": "Ne pas charger ni alimenter l'appareil; écarter l'achat tant que la batterie n'est pas prise en charge en sécurité.",
    "board": "Ne pas chiffrer une réparation avant diagnostic de la carte et devis.",
    "lock": "Exiger que le vendeur retire le verrouillage légitimement et le démontre avant toute décision.",
    "for_parts": "Demander quelles pièces manquent et quel diagnostic a motivé la vente pour pièces.",
    "connection": "Demander les symptômes, voyants et tests déjà faits; la cause logicielle ou physique reste inconnue.",
    "leak": "Ne pas alimenter en présence de liquide; demander d'où provient la fuite et un diagnostic existant.",
    "movement": "Demander la référence et les observations déjà faites; ne rien forcer ni supposer quelle pièce est en cause.",
    "safety_hazard": "Ne pas alimenter ni tester. Écarter l'achat sans évaluation préalable par un professionnel.",
    "generic_defect": "Demander ce qui ne fonctionne pas, depuis quand et une vidéo des tests déjà faits.",
}


def _clauses(title, description):
    for source, value in (("titre", title), ("description", description)):
        for sentence in SPLIT.split(str(value or "")[:FIELD_LIMIT]):
            sentence = " ".join(sentence.split())
            norm = _plain(sentence)
            if norm:
                yield source, sentence, norm


def _hit(pattern, text):
    return next((match for match in pattern.finditer(text)
                 if not NEGATION.search(text[max(0, match.start() - 34):match.start()].strip())), None)


def _proof(code, label, source, sentence, match=None):
    excerpt = sentence[:180]
    if match is not None and match.group() not in _plain(excerpt):
        # Keep the actual seller phrase visible even far into a long sentence.
        tokens = [m for m in re.finditer(r"\w+", sentence) if _plain(m.group())]
        index = max(0, len(match.string[:match.start()].split()))
        if index < len(tokens):
            anchor = tokens[index].start()
            left = max(0, anchor - 55)
            excerpt = ("…" if left else "") + sentence[left:left + 177]
    return {"code": code, "label": label, "source": source, "excerpt": excerpt}


def _part_is_the_offer(text):
    for match in PART_ALONE.finditer(text):
        left = text[max(0, match.start() - 24):match.start()].strip()
        if NEGATION.search(left):
            continue
        if match.group() in {"boite vide", "empty box", "lege doos"} and any(
                included.start() <= match.start() < included.end()
                for included in INCLUDED_PACKAGING.finditer(text)):
            continue
        if re.search(r"\b(?:avec|with|met)(?: (?:un|une|le|la|the|een))?$", left):
            continue
        return True
    return False


def investigate_repair(title, description=""):
    """Review an explicitly faulty whole device; otherwise return None.

    Evidence describes the seller's words, not verified condition. Nothing in
    the result assigns a model, price, repair cost, margin or automatic verdict.
    """
    title_n = _plain(title)
    if not title_n:
        return None
    desc_n = _plain(str(description or "")[:FIELD_LIMIT])
    if _part_is_the_offer(title_n) or COMPATIBILITY.search(title_n) or SERVICE_OFFER.search(title_n):
        return None
    if PART_HEAD.search(title_n):
        return None
    # Prefer product identity from title. A part sold on its own does not
    # become a device just because the description names a compatible device.
    family = next((name for name, cue in FAMILIES if cue.search(title_n)), None)
    if not family and any(_hit(WHOLE_ITEM, norm) for _, _, norm in _clauses(title, description)):
        family = next((name for name, cue in FAMILIES if cue.search(desc_n)), "other")
    if not family:
        return None
    if any(_part_is_the_offer(norm) or PART_HEAD.search(norm) and
           re.search(r"\b(?:sans|geen|no|without|zonder) (?:la |de |the )?console\b", norm)
           for source, _, norm in _clauses("", description)):
        # Avoid claiming the product itself is sold when the description
        # explicitly changes the offer to accessory-only.
        return None
    faults, risks = {}, {}
    works = None
    for source, sentence, norm in _clauses(title, description):
        for code, label, pattern in FAULT_PATTERNS:
            match = _hit(pattern, norm)
            if match:
                faults.setdefault(code, _proof(code, label, source, sentence, match))
        if _hit(BROKEN_FOR_PARTS, norm):
            faults.setdefault("for_parts", _proof("for_parts", "Vendu pour pièces", source, sentence))
        if _hit(UNTESTED, norm):
            risks.setdefault("untested", _proof("untested", "Absence de test signalée", source, sentence))
        if (match := _hit(MISSING_ACCESSORY, norm)):
            risks.setdefault("missing_accessory", _proof("missing_accessory", "Accessoire manquant", source, sentence, match))
        if _hit(WORKING, norm):
            works = works or (source, sentence)
    if not faults:
        return None
    if family == "other" and set(faults) == {"for_parts"} and not any(
            cue.search(title_n) for _, cue in FAMILIES):
        return None  # An unidentified whole offer still requires a declared fault.
    if len(faults) > 1 and "generic_defect" in faults:
        del faults["generic_defect"]
    for code, evidence in faults.items():
        if code in SAFETY_BLOCKED or code in HARD or code == "for_parts":
            risks.setdefault(code, evidence.copy())
    if LOT.search(title_n):
        risks["lot"] = _proof("lot", "Lot déclaré : vérifier les unités et leur état", "titre", str(title))
    if works and (set(faults) & {"generic_defect", "power", "board", "for_parts", "intermittent_failure"}):
        risks["contradiction"] = _proof(
            "contradiction", "Fonctionnement et panne simultanément signalés", *works)
    checks = [
        "Demander la référence exacte sur l'étiquette et une preuve que l'appareil complet est inclus.",
    ]
    blocked = SAFETY_BLOCKED & faults.keys()
    for code in faults:
        if not blocked or code in blocked:
            checks.append(CHECKS[code])
    if "missing_accessory" in risks:
        checks.append("Confirmer les accessoires manquants et prévoir leur coût avant de calculer une marge.")
    if "untested" in risks and not blocked:
        checks.append("Ne pas traiter l'appareil comme fonctionnel sans vidéo de test.")
    if "lot" in risks:
        checks.append("Demander le prix et l'état de chaque appareil séparément.")
    return {
        "family": family, "identified_model": None,
        "safety_blocked": bool(blocked),
        "faults": list(faults.values()), "risks": list(risks.values()),
        "checks": list(dict.fromkeys(checks)), "status": "A_VERIFIER",
    }
