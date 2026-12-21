"""Offline regression fixtures for ambiguous marketplace titles."""
import unittest

import listing_analysis as analysis
import vinted_api_light as bot


def rule_for(name, *, kind="GAME", platform=None, minimum=0, must=None):
    query = name.lower()
    search = {"name": name, "query": query, "price_to": 100}
    rule = {"label": name, "product_type": kind, "resale_low": 160,
            "must_contain": must or [],
            "platform_any": [platform] if platform else [],
            "bundle_min_items": minimum}
    search["rules"] = [rule]
    return search, rule


class PlatformTests(unittest.TestCase):
    def assert_match(self, title, rule, expected):
        _, matched, _ = bot.match_listing(title, 15, {}, rule_index=[rule])
        self.assertEqual(matched is not None, expected, title)

    def test_wii_and_wii_u_are_not_aliases(self):
        wii = rule_for("Mario Kart Wii", platform="wii", must=["mario kart"])
        for title in ("Mario Kart Wii U", "Mario Kart WiiU", "Mario Kart Wii-U"):
            with self.subTest(title=title):
                self.assert_match(title, wii, False)
        self.assert_match("Mario Kart Wii", wii, True)

    def test_switch_2_does_not_inherit_switch_game_rule(self):
        switch = rule_for("Mario Kart Nintendo Switch", platform="switch", must=["mario kart"])
        self.assert_match("Mario Kart Nintendo Switch 2", switch, False)
        self.assert_match("Mario Kart Nintendo Switch", switch, True)

    def test_conflicting_title_does_not_get_switch_price(self):
        switch = rule_for("Mario Kart Nintendo Switch", platform="switch", must=["mario kart"])
        self.assert_match("Mario Kart Wii U / Nintendo Switch", switch, False)

    def test_mixed_console_models_not_one_switch(self):
        switch = rule_for("Nintendo Switch OLED", kind="CONSOLE", must=["switch", "oled"])
        self.assert_match("Lot consoles Nintendo Switch OLED et Wii U", switch, False)


class BundleAndAccessoryTests(unittest.TestCase):
    def test_bundle_count_is_attached_to_the_games(self):
        lot = rule_for("Lot Nintendo Switch", minimum=5, platform="switch", must=["lot"])
        for text, expected in (
                ("Lot Nintendo Switch Mario Kart 8", False),
                ("Lot Nintendo Switch OLED 64 Go et 3 jeux", False),
                ("Lot Nintendo Switch 5 jeux", True),
                ("Lot Nintendo Switch 5 jeux ou 3 jeux", False),
                ("Lot 5 jeux Nintendo Switch / Wii U", False)):
            with self.subTest(title=text):
                self.assertEqual(bot.match_listing(text, 20, {}, rule_index=[lot])[1]
                                 is not None, expected)

    def test_single_game_rule_does_not_price_a_bundle(self):
        game = rule_for("Mario Kart Nintendo Switch", platform="switch", must=["mario kart"])
        for title in ("Lot de 5 jeux Nintendo Switch dont Mario Kart",
                      "Lot Mario Kart Nintendo Switch",
                      "Lot de 8 jeux", "Lot de 5 jeux Wii U et Switch"):
            with self.subTest(title=title):
                _, rule, reason = bot.match_listing(title, 20, {}, rule_index=[game])
                self.assertIsNone(rule)
                self.assertTrue(reason)

    def test_accessories_named_first_or_only_not_hardware(self):
        console = rule_for("Nintendo Switch OLED", kind="CONSOLE", must=["switch", "oled"])
        for title in ("Lot de 2 manettes pour console Nintendo Switch OLED",
                      "Console Nintendo Switch OLED dock uniquement"):
            with self.subTest(title=title):
                self.assertTrue(analysis.accessory_subject(title))
                self.assertIsNone(bot.match_listing(title, 90, {}, rule_index=[console])[1])
        for title in ("Console Nintendo Switch OLED avec manette",
                      "Console Nintendo Switch OLED seule sans dock"):
            with self.subTest(title=title):
                self.assertFalse(analysis.accessory_subject(title))
                self.assertIsNotNone(bot.match_listing(title, 90, {}, rule_index=[console])[1])

    def test_uncertain_lot_and_console_without_games(self):
        details = analysis.analyse("Lot Nintendo Switch et accessoires")
        self.assertEqual(details["type"]["valeur"], analysis.LOT)
        self.assertIsNone(details["quantite"]["valeur"])
        self.assertTrue(details["doutes"])
        self.assertNotEqual(analysis.listing_type("Nintendo Switch sans jeu")[0],
                            analysis.BOITE_VIDE)
        self.assertEqual(analysis.quantity("Xbox Series X 2 manettes")[0], 1)
        self.assertEqual(analysis.quantity("Lot de 5 jeux Switch")[0], 5)

    def test_no_phantom_accessories_from_compatible_or_separate_language(self):
        names = {item["valeur"] for item in analysis.accessories(
            "Switch OLED", "Compatible avec dock. Chargeur vendu séparément. HDMI inclus.")}
        self.assertEqual(names, {"câble HDMI"})
        self.assertEqual(analysis.listing_type(
            "Pack Nintendo Switch", "Dock vendu seul, sans console.")[0], analysis.ACCESSOIRE)


if __name__ == "__main__":
    unittest.main()
