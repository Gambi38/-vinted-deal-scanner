# Lecture sémantique locale facultative (Windows)

Le module `photo_semantic.py` accepte des octets JPEG/PNG fournis manuellement.
Il ne télécharge aucune photo et ne doit pas être appelé depuis le scanner
automatique. Il nettoie l'image, retire ses métadonnées et la réduit à 768 px,
puis contacte uniquement `127.0.0.1`, sans proxy, sans redirection et sans outil.
Aucune photo n'est écrite par ce module. Le serveur local tiers peut avoir ses
propres journaux.

Modèle vérifié : [Qwen2.5-VL-3B-Instruct GGUF, LM Studio Community](https://huggingface.co/lmstudio-community/Qwen2.5-VL-3B-Instruct-GGUF), Q4_K_M avec projecteur visuel, 3,27 Go. Les commandes suivantes démarrent un serveur local qui ne doit pas être exposé au réseau :

    lms get https://huggingface.co/lmstudio-community/Qwen2.5-VL-3B-Instruct-GGUF --gguf --yes
    lms load qwen2.5-vl-3b-instruct --gpu max --context-length 4096 --parallel 1 --identifier vinted-photo-qwen --ttl 900 -y
    lms server start --bind 127.0.0.1 --port 1234

    from photo_semantic import analyze_photo
    result = analyze_photo(raw_jpeg_or_png, model="vinted-photo-qwen")

Le statut `ok` signifie que la réponse structurée était valide, pas que
l'observation est vraie. Les classes sont `device`, `box`, `accessory` et
`unknown`. La réponse reste un indice, pas une identification du modèle, un
diagnostic de panne, une authentification, un prix ou un motif d'achat.

Essai local : boîte, téléphone, câble et fond vide dessinés, 4 catégories
attendues sur 4. Le modèle a toutefois inventé des objets sur le fond vide
tout en choisissant `unknown`. Il peut répondre en anglais. Le premier appel
a pris 2,82 s et les suivants 0,77 à 0,83 s sur ce PC. Cela ne mesure pas
l'exactitude ni les performances sur de vraies annonces.
