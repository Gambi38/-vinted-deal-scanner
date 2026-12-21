# Rejeu isole du radar et de l'interface

Depuis la racine du projet (PowerShell) :

    $env:PYTHONDONTWRITEBYTECODE="1"
    py qa_offline/replay_benchmark.py --strict
    py qa_offline/edge_mock_filters.py

Le premier script affiche un document JSON. Sans --strict, les ecarts de
classification sont affiches sans bloquer la commande ; les erreurs
d'execution continuent de retourner un code non nul. Avec --strict, tout
ecart du contrat ou toute regression des filtres/etats fait echouer le test.

- 30 annonces fictives, dont cinq motifs tires des tests historiques (titres
  remodeles, aucun identifiant/seller de la plateforme). Horloge, frais,
  regles et comparables sont fixes.
- Le test passe dans scan_search, son dedoublonnage, le vrai ComparableIndex,
  le parseur des fiches, leur enrichissement et le filtre final des candidats.
  Les fonctions de transport du catalogue et des fiches sont remplacees par
  les donnees de test ; aucune actualite, ni lecture de cache prive.
- Conditions couvertes : candidats clairs, a verifier, piste plus ancienne
  mais disponible, decouverte plausible, prix excessif, faux accessoires,
  date inconnue, description qui contredit le titre et prix/age de la fiche
  qui contredisent ceux du catalogue.
- Six etats de vitesse : disponible, vendue vite, vendue plus tard,
  reservee, retiree, encore inconnue. Une disparition n'est jamais comptee
  comme vente sans la preuve de la fiche.
- Le rejeu des reparations couvre les bornes, la marge minimale, les pannes
  douteuses, les exclusions et le deuxieme passage. Edge execute le vrai
  ui/index.html dans un profil temporaire, avec toutes les routes interceptees.
  Le faux POST appelle le vrai dashboard.build_command mais ne lance aucune
  commande ; aucun serveur, aucune notification ni session Vinted.
- VINTED_DATA_DIR pointe sur des dossiers temporaires nettoyes en sortie.
  Le test scanner bloque aussi la resolution DNS et les connexions Python
  pendant le traitement. Le test Edge ne charge aucune URL externe.
- --repo permet de comparer avec une copie d'une autre revision produite par
  git archive (ne pas modifier les fichiers de travail). Le test Edge
  requiert Python Playwright et Microsoft Edge installe, avec --edge si le
  chemin de l'executable differe. Aucun navigateur n'est telecharge.

Mesures sur cet echantillon synthetique uniquement : pas d'estimation du
rappel reel, de la vitesse Vinted, de l'exactitude OCR, du prix vendu ou de
la rentabilite future. Le temps local affiche dans le JSON est indicatif.
