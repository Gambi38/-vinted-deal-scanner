"""Format Next.js relevé sur vinted.be le 18/12/2026 (réduit à l'essentiel)."""
import json
import unittest

from id_clock import IdClock
from web_catalog import embedded_catalog, flight_catalog, stamp_estimated_ages

ENTRY = {
    "id": 11252913752,
    "productItem": {
        "id": 11252913752,
        "title": "Nintendo Switch Lite | Super5 OLED Touch",
        "url": "/items/11252913752-nintendo-switch-lite",
        "favouriteCount": 3,
        "price": {"amount": "249.00", "currencyCode": "EUR"},
        "totalItemPrice": {"amount": "262.15", "currencyCode": "EUR"},
        "isPromoted": False,
        "thumbnailUrl": "https://images1.vinted.net/t/a/310x430/x.webp",
        "user": {"id": 256849212, "photo": None, "isBusiness": False},
        "photos": [{"url": "https://images1.vinted.net/t/a/f800/x.webp", "isMain": True}],
        "itemBox": {"firstLine": "Nintendo", "secondLine": "Bon état"},
    },
    "catalogTracking": {"contentSource": "search"},
}


def page(entries, split=False):
    flight = ('1:"$Sreact.fragment"\n9:["$","div",null,{"catalog":{"general":{},'
              '"items":{"items":' + json.dumps(entries) + ',"uiState":"SUCCESS"}}}]\n')
    parts = [flight[:120], flight[120:]] if split else [flight]
    return "".join(
        f'<script>self.__next_f.push([1,{json.dumps(part)}])</script>' for part in parts)


class FlightCatalogTests(unittest.TestCase):
    def test_items_are_mapped_to_catalog_shape(self):
        items = flight_catalog(page([ENTRY]))
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(item["id"], 11252913752)
        self.assertEqual(item["title"], "Nintendo Switch Lite | Super5 OLED Touch")
        self.assertEqual(item["price"]["amount"], "249.00")
        self.assertEqual(item["favourite_count"], 3)
        self.assertFalse(item["user"]["is_business"])
        self.assertTrue(item["photo"]["url"].endswith("f800/x.webp"))

    def test_payload_split_across_several_pushes(self):
        self.assertEqual(len(flight_catalog(page([ENTRY, ENTRY], split=True))), 2)

    def test_embedded_catalog_falls_back_to_flight(self):
        self.assertEqual(embedded_catalog(page([ENTRY]))[0]["id"], 11252913752)

    def test_empty_search_is_an_empty_list_not_an_error(self):
        self.assertEqual(flight_catalog(page([])), [])

    def test_unknown_page_is_none(self):
        self.assertIsNone(flight_catalog("<html><body>rien</body></html>"))

    def test_estimated_age_from_item_number(self):
        items = flight_catalog(page([ENTRY]))
        older = dict(items[0], id=11252913752 - 150 * 600)   # 10 min plus tôt
        clock = IdClock()
        stamp_estimated_ages(items + [older], clock, now=2_000_000_000)
        self.assertEqual(items[0]["created_at_ts"], 2_000_000_000)
        self.assertEqual(older["created_at_ts"], 2_000_000_000 - 600)
        self.assertTrue(older["created_estimated"])

    def test_category_filter_in_search_url(self):
        from urllib.parse import parse_qs, urlsplit
        from web_catalog import CATEGORY_CONSOLES, search_url
        url = search_url("https://www.vinted.be", "ps5 hs", 300, 1, (CATEGORY_CONSOLES,))
        params = parse_qs(urlsplit(url).query)
        self.assertEqual(params["catalog[]"], ["3025"])
        self.assertEqual(params["price_to"], ["300.0"])
        self.assertNotIn("catalog[]", parse_qs(urlsplit(search_url(
            "https://www.vinted.be", "ps5")).query))

    def test_real_timestamp_is_never_overwritten(self):
        item = {"id": 5, "created_at_ts": 123}
        stamp_estimated_ages([item], IdClock(), now=2_000_000_000)
        self.assertEqual(item["created_at_ts"], 123)


if __name__ == "__main__":
    unittest.main()
