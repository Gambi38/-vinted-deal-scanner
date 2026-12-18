# MBK Scanner

Bot qui repère les bonnes affaires sur Vinted, les classe et t'alerte.

## Interface

Double-clique sur `lancer_interface.bat`, ou lance :

```
python dashboard.py
```

L'interface s'ouvre sur http://127.0.0.1:8765 (accessible uniquement depuis ton PC).

- **Flux live** : toutes les affaires trouvées, classées. Le bouton **Acheter ↗** ouvre
  l'annonce : il ne reste qu'à cliquer « Acheter » sur Vinted. **Offre** copie un message
  d'offre à -10 %. 👍 / 👎 enregistrent ton avis dans `historique_annonces.jsonl`.
  Active **Notifications** et **Son** pour être prévenu dès qu'une affaire tombe.
- **Scalper un article** : donne un article précis (ex. « Nintendo Switch OLED »).
  *Surveiller en continu* relit les annonces les plus récentes toutes les ~45 s ;
  *Les moins chers maintenant* classe tout de suite les annonces exactes les moins chères,
  frais de port compris.
- **Vitesse de vente** : les produits qui partent en moins de 30 minutes, et à quel prix.
  Le scanner classe ces produits en premier.
- **Moteur** : lance le scanner général (un passage ou en continu) et affiche les journaux.

## Sur iPhone / iPad

`lancer_interface.bat` rend l'interface accessible sur le Wi-Fi de la maison
(`python dashboard.py --mobile`). Le lien à ouvrir dans Safari s'affiche dans la fenêtre
noire et dans l'onglet **Moteur** (« Sur ton iPhone / iPad »). Il contient un code d'accès
(`runtime_data/code_acces_mobile.txt`) : sans lui, l'interface refuse l'appareil. Une fois
ouvert, Partager › « Sur l'écran d'accueil » l'installe comme une appli. Le PC doit rester
allumé avec l'interface lancée.

Au premier lancement, Windows demande l'accès réseau : autorise « Réseaux privés ».
Pour changer le code, supprime `code_acces_mobile.txt` et relance.

## Découvertes hors liste

À chaque passage, le scanner réserve 2 recherches d'exploration (`exploration_queries`
dans config.json), d'abord les thèmes qu'il connaît le moins. Toute annonce lue alimente
`runtime_data/comparables.json`. Un produit inconnu nettement moins cher que des annonces
semblables (≥ 6 semblables, ≤ 55 % de leur médiane, écart ≥ 15 €) remonte en
**Découverte** avec ses preuves — jamais en affaire validée.

## Apprentissage

Sur chaque carte, **Décision…** enregistre un motif (bonne piste, mauvais modèle, panne
trop risquée, marge insuffisante, déjà vendue) dans `decisions.jsonl`, et **J'ai acheté…**
le coût réel puis la revente et le délai dans `achats.jsonl`. Une annonce disparue n'est
jamais une étiquette.

Onglet **Apprentissage** › *Réentraîner et comparer* (`python learning.py`) : apprend sur
les décisions anciennes, rejoue les 30 % les plus récentes et compte les opportunités
réellement rentables dans le top 10 de chaque journée, pour le tri actuel et le tri appris.
Le tri appris n'est utilisé que s'il gagne plus de journées qu'il n'en perd avec une avance
nette. Il faut au moins 30 annonces jugées dont 5 positives.

**Annonces manquées** (onglet Apprentissage, ou `python missed_listings.py <lien>`) : colle le
lien d'une bonne annonce que le bot n'a pas remontée. Il lit la page entière et la fait passer
par chacune de ses étapes (statut, recherches, fraîcheur, filtres, produit, rentabilité,
analyse, réparation, découverte) pour dire où et pourquoi il l'a ratée, avec quoi corriger.
Résultats dans `manquees.jsonl` ; chaque annonce devient une « bonne piste ».

## Comprendre une annonce

`listing_analysis.py` lit titre, description (page de l'annonce, pour les 8 meilleurs
candidats de chaque passage) et état Vinted ensemble, et garde la preuve de chaque
information : fonctionnement (testé / non testé / ne fonctionne pas — trois états
distincts), type d'annonce (complet, console seule, accessoire, boîte vide, lot, pour pièces),
quantité, accessoires inclus. Une contradiction devient un **doute** affiché. Le classement
utilise la marge prudente × la solidité des preuves ÷ le délai de revente estimé.

Les annonces rentables publiées depuis plus de 30 min (jusqu'à 6 h) et celles un peu trop
chères (jusqu'à +35 % du prix plafond, « À négocier ») remontent en **Pistes**.

## Vitesse de vente

`velocity.py` compare chaque lecture « plus récent d'abord » à la précédente : une annonce
qui disparaît alors qu'une annonce plus ancienne est encore affichée a été vendue, réservée
ou retirée. Les annonces encore en ligne après 30 min comptent comme lentes. Les données
s'accumulent dans `runtime_data/vitesse_*.json`.

## Âge des annonces

Depuis décembre 2026, Vinted n'affiche plus la date de publication dans le catalogue.
`id_clock.py` l'estime d'après le numéro de l'annonce (≈ 150 annonces créées par seconde,
recalibré automatiquement).

## Tests

```
python -m unittest discover -p "test_*.py"
```

`test_false_positive_history.py` rejoue tous les anciens faux positifs : le bot ne doit plus
jamais en faire une alerte.
