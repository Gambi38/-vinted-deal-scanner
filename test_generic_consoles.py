"""Consoles annoncées sans modèle précis (« PlayStation 5 », « Xbox one »).

Avant, ces annonces fréquentes n'étaient jamais reconnues : le catalogue
exigeait « ps5 » écrit en abrégé et le modèle exact (Disc, Digital, Slim…).
Les règles « modèle à confirmer » les estiment comme la version la moins chère
et n'acceptent qu'un titre qui ne parle que de la console.
"""
import unittest

import missed_listings as ml
from product_classifier import canonicalize_product_title


class GenericConsoleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = ml.build_context()

    def label(self, title, price):
        bot = self.ctx["bot"]
        _, rule, _ = bot.match_listing(
            title, float(price), self.ctx["cfg"], item_text="", rule_index=self.ctx["rule_index"],
            reference_catalog=self.ctx["reference"], device_catalog=self.ctx["devices"])
        return (rule or {}).get("label")

    def test_full_playstation_name_is_shortened(self):
        self.assertEqual(canonicalize_product_title("PlayStation 5"), "ps5")
        self.assertEqual(canonicalize_product_title("Play Station 4 noire"), "ps4 noire")
        self.assertEqual(canonicalize_product_title("playstation4"), "ps4")
        self.assertEqual(canonicalize_product_title("PlayStation Vita"), "playstation vita")

    def test_generic_titles_are_recognised(self):
        for title, price, expected in (
            ("PlayStation 5", 150, "PlayStation 5 (modèle à confirmer)"),
            ("ps5 blanche", 150, "PlayStation 5 (modèle à confirmer)"),
            ("Playstation 4", 30, "PlayStation 4 (modèle à confirmer)"),
            ("Console PS4 noire", 30, "PlayStation 4 (modèle à confirmer)"),
            ("Xbox one 500 Go", 25, "Xbox One (modèle à confirmer)"),
            ("Nintendo 3ds", 38, "Nintendo 3DS (modèle à confirmer)"),
        ):
            with self.subTest(title=title):
                self.assertEqual(self.label(title, price), expected)

    def test_precise_model_still_wins(self):
        self.assertEqual(self.label("PlayStation 5 Digital", 180), "PlayStation 5 Digital")
        self.assertEqual(self.label("Nintendo 3DS XL", 70), "Nintendo 3DS XL")
        # La capacité après le modèle n'est plus prise pour le nom d'un jeu.
        self.assertEqual(self.label("Xbox one  S 1TB", 35), "Xbox One S")

    def test_games_and_accessories_are_not_consoles(self):
        for title, price in (
            ("Football Manager 2024 Console – PS5", 8),
            ("Rust Console Edition aggiornamento gratuito Ps5", 20),
            ("Conjunto de ocho juegos para la consola PlayStation 5.", 140),
            ("Playstation 4 Red Dead Redemption II 2 Ultimate Edition Steelbook", 20),
            ("Manette PS5", 20), ("FIFA 24 PS5", 10), ("PlayStation Portal PS5", 140),
            ("PS VR2 PS5", 150), ("Façade PS5", 15), ("Caméra PS4", 10),
            ("Kinect Xbox one", 15), ("Volant Xbox one", 30), ("Jeu 3DS Pokémon X", 15),
            ("Coque 3DS", 5), ("Lot de 5 jeux PS4", 20), ("Xbox 360", 30),
        ):
            with self.subTest(title=title):
                label = self.label(title, price) or ""
                self.assertNotIn("à confirmer", label)


if __name__ == "__main__":
    unittest.main()
