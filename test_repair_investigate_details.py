import asyncio,json,unittest
import repair_mode as rm, repair_scanner as rs
class DetailsTesting(unittest.TestCase):
    def test_explicit_sold_is_removed_and_live_quoted_fault_is_reviewed(self):
        class Reader:
            stopped=None
            async def item_page(self,id,limiter):
                flags={"is_closed":True,"can_buy":False} if id=="1" else {"is_closed":False,"can_buy":True}
                d={"@type":"Product","name":"Visseuse Festool T18+ mandrin bloqué","description":"Le mandrin est bloqué","offers":{"price":60}}
                return 200,'<script type="application/ld+json">'+json.dumps(d)+'</script>'+json.dumps(flags)
        c=rm.load_catalog()
        row=rm.evaluate("Visseuse Festool T18+ mandrin bloqué",60,c)
        self.assertTrue(row["decouverte"])
        rows=[{**row,"id":n,"title":"Visseuse Festool T18+ mandrin bloqué"} for n in ("1","2")]
        kept, checked=asyncio.run(rs.investigate_candidates(rows,Reader(),None,c,2))
        self.assertEqual(checked,2)
        self.assertEqual([x["id"] for x in kept],["2"])
        self.assertTrue(kept[0]["description_lue"])
        self.assertIsNone(kept[0]["plafond"])


    def test_unavailable_or_unread_never_leave_a_deal(self):
        class Reader:
            stopped = None
            async def item_page(self, ident, limiter):
                return int(ident), ""
        c = rm.load_catalog()
        rows = [dict(id=str(code), title="Console", prix=60, statut=rm.AFFAIRE,
                     marge=140, plafond=110) for code in (403, 429, 0)]
        result, checked = asyncio.run(rs.investigate_candidates(rows, Reader(), None, c, 2))
        self.assertEqual(checked, 2)
        self.assertEqual(len(result), 3)
        for row in result:
            self.assertEqual(row["statut"], rm.A_VERIFIER)
            self.assertIsNone(row["marge"])
            self.assertIsNone(row["plafond"])

    def test_title_disagrees_even_when_price_and_status_match(self):
        class Reader:
            stopped = None
            async def item_page(self, ident, limiter):
                data = {"@type":"Product","name":"Nintendo Switch Lite","offers":{"price":60}}
                return 200, '<script type="application/ld+json">'+json.dumps(data)+'</script>{"can_buy":true}'
        c = rm.load_catalog()
        row = dict(id="1", title="Nintendo Switch OLED", prix=60, statut=rm.AFFAIRE,
                   marge=140, plafond=110)
        result, checked = asyncio.run(rs.investigate_candidates([row], Reader(), None, c, 1))
        self.assertEqual(checked, 1)
        self.assertEqual(result[0]["statut"], rm.A_VERIFIER)
        self.assertIsNone(result[0]["plafond"])
        self.assertTrue(any("Nintendo Switch Lite" in reason for reason in result[0]["manque"]))
