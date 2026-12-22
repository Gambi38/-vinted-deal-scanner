import unittest

import missed_listings as ml


def details(title, price, description="", etat="Très bon état", statut="en_ligne"):
    return {"titre": title, "prix": price, "description": description, "etat": etat,
            "statut": statut, "nb_photos": 4, "photos": ["https://images1.vinted.net/x.webp"],
            "ajoute": "Il y a 20 minutes", "age_heures": 20 / 60}


class MissedListingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = ml.build_context()

    def steps(self, result):
        return {s["etape"]: s for s in result["etapes"]}

    def test_link_parsing(self):
        self.assertEqual(ml.extract_item_id("https://www.vinted.be/items/11252913752-switch-oled"),
                         "11252913752")
        self.assertIsNone(ml.extract_item_id("https://www.vinted.be/catalog"))

    def test_known_cheap_product_passes_every_step(self):
        result = ml.diagnose("11250000000", details("Elden Ring PS5", 10,
                                                    "Jeu testé, fonctionne, comme neuf"), self.ctx)
        steps = self.steps(result)
        self.assertTrue(steps["Produit reconnu"]["ok"])
        self.assertIn("Elden Ring", result["produit"])
        self.assertTrue(steps["Rentabilité"]["ok"])
        self.assertEqual(result["verdict"], "Aucun blocage trouvé")

    def test_unknown_product_is_explained(self):
        result = ml.diagnose("11250000001", details("Lego Technic Bugatti Chiron 42083 complet", 150), self.ctx)
        self.assertFalse(self.steps(result)["Produit reconnu"]["ok"])
        self.assertIn("catalogue", result["suggestion"])

    def test_sold_listing_is_reported_first(self):
        result = ml.diagnose("11250000002", details("Elden Ring PS5", 10, statut="vendue"), self.ctx)
        self.assertEqual(result["verdict"], "Statut")
        self.assertIn("vendue", result["explication"].lower())

    def test_empty_box_in_description_is_caught(self):
        result = ml.diagnose("11250000003", details("Elden Ring PS5", 10, "Boîte vide, sans le jeu"), self.ctx)
        self.assertFalse(self.steps(result)["Analyse de l'annonce"]["ok"])

    def test_too_old_listing_is_explained(self):
        info = details("Elden Ring PS5", 10)
        info["age_heures"], info["ajoute"] = 11.0, "Il y a 11 heures"
        result = ml.diagnose("11250000004", info, self.ctx)
        self.assertEqual(result["verdict"], "Fraîcheur")
        self.assertIn("11 h", result["explication"])

    def test_manual_entry_is_analysed_without_the_page(self):
        info = ml.manual_details("  Elden Ring   PS5 ", 10, "Jeu testé, fonctionne", "Très bon état")
        self.assertEqual(info["titre"], "Elden Ring PS5")
        self.assertEqual(info["source"], "manuel")
        result = ml.diagnose("11250000005", info, self.ctx)
        steps = self.steps(result)
        self.assertTrue(result["saisie_manuelle"])
        self.assertTrue(steps["Statut"]["ok"])
        self.assertIn("saisie manuelle", steps["Statut"]["detail"])
        self.assertTrue(steps["Produit reconnu"]["ok"])
        self.assertTrue(steps["Rentabilité"]["ok"])

    def test_search_coverage(self):
        self.assertEqual(ml.covering_queries("Super Switch OLED blanche", "", ["switch oled", "ps5"]),
                         ["switch oled"])


if __name__ == "__main__":
    unittest.main()
