"""Extrait réduit d'une vraie page d'annonce (vinted.be, 18/12/2026)."""
import unittest

from item_details import parse_item_page

PAGE = (
    '<script type="application/ld+json">{"@type":"Product","name":"Console Nintendo Switch - '
    'Modello OLED Blu Neon/Rosso Neon - 64GB. Con due giochi","description":"Console e giochi '
    'completamente nuovi comprati\\nun mese fa e usati due volte","image":"https://images1.vinted.net/t/a/f800/x.webp",'
    '"brand":{"@type":"Brand","name":"Nintendo"},"offers":{"@type":"Offer","price":320,'
    '"availability":"https://schema.org/InStock","itemCondition":"https://schema.org/NewCondition"}}</script>'
    '<script>self.__next_f.push([1,"{\\"code\\":\\"status\\",\\"data\\":{\\"id\\":50,\\"title\\":\\"État\\",'
    '\\"value\\":\\"Neuf sans étiquette\\"},\\"type\\":\\"faq\\"},{\\"code\\":\\"upload_date\\",\\"data\\":'
    '{\\"title\\":\\"Ajouté\\",\\"value\\":\\"Il y a 3 heures\\"},\\"type\\":\\"text\\"}'
    '\\"catalog_id\\":\\"3025\\",\\"feedback_reputation\\":0.94,'
    '\\"is_closed\\":false,\\"is_reserved\\":false,\\"is_hidden\\":false,\\"can_buy\\":true,'
    '\\"id\\":\\"02_00cfb_248yNLo3eVemH6ZETAU93nZi\\",\\"id\\":\\"02_00abc_XyZ123\\""])</script>'
)


class ItemPageTests(unittest.TestCase):
    def test_fields_are_read_from_the_page(self):
        d = parse_item_page(PAGE)
        self.assertTrue(d["titre"].startswith("Console Nintendo Switch"))
        self.assertIn("usati due volte", d["description"])
        self.assertEqual(d["marque"], "Nintendo")
        self.assertEqual(d["prix"], 320)
        self.assertEqual(d["etat"], "Neuf sans étiquette")
        self.assertEqual(d["etat_schema"], "Neuf")
        self.assertEqual(d["ajoute"], "Il y a 3 heures")
        self.assertEqual(d["categorie_id"], 3025)
        self.assertEqual(d["note_vendeur"], 4.7)
        self.assertEqual(d["nb_photos"], 2)
        self.assertEqual(d["statut"], "en_ligne")
        self.assertTrue(d["disponible"])

    def test_video_game_platform(self):
        page = PAGE + ('<div itemProp="video_game_platform"><a href="/catalog?x" class="inverse" '
                       'itemProp="url" data-testid="item-attributes-video_game_platform-link">'
                       'Nintendo Switch</a></div>')
        self.assertEqual(parse_item_page(page)["plateforme"], "Nintendo Switch")
        self.assertIsNone(parse_item_page(PAGE)["plateforme"])

    def test_relative_age(self):
        from item_details import relative_age_hours
        self.assertEqual(parse_item_page(PAGE)["age_heures"], 3.0)
        self.assertEqual(relative_age_hours("Il y a 11 heures"), 11.0)
        self.assertEqual(relative_age_hours("Il y a 25 minutes"), 25 / 60)
        self.assertEqual(relative_age_hours("Il y a un jour"), 24.0)
        self.assertEqual(relative_age_hours("2 uur geleden"), 2.0)
        self.assertEqual(relative_age_hours("À l'instant"), 0.0)
        self.assertIsNone(relative_age_hours("hier soir"))

    def test_missing_page_invents_nothing(self):
        d = parse_item_page("", 404)
        self.assertEqual(d["statut"], "retiree")
        self.assertIsNone(d["description"])
        self.assertIsNone(d["note_vendeur"])


if __name__ == "__main__":
    unittest.main()
