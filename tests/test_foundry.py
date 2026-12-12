"""Offline tests of the sets the Foundry builds from other weapons.  On warframe.market "Akvasto Prime
Set" is a blueprint and a link; the game builds the weapon from that link and two built Vasto Prime,
which are a set of their own.  The set is counted and priced as it is traded, and what the Foundry
takes on top of it is told apart.  No network, no real inventory.

    python -m unittest discover -s tests -v
"""
from __future__ import annotations

import unittest
from types import SimpleNamespace

import test_core  # noqa: F401  (first: it points the app at throw-away folders)
from test_core import make_catalog, part
from test_features import order, put
from test_goals import Market, catalog, clean, sell, state

from primesets import analysis, goals, inventory, server  # noqa: E402

AKVASTO = {"akvasto_prime_blueprint": 1, "akvasto_prime_link": 1}
TWO_VASTO = {"slug": "vasto_prime_set", "title": "Васто Прайм", "title_en": "Vasto Prime", "thumb": "", "count": 2}
INTO_AKVASTO = {"slug": "akvasto_prime_set", "title": "Аквасто Прайм", "count": 2}


# --------------------------------------------------------------------------- which sets are such
class WhichSets(unittest.TestCase):
    def test_a_blueprint_and_a_link_named_after_another_set(self):
        # of the five sets only Akvasto Prime: Akstiletto Prime has a barrel and a receiver of its own
        self.assertEqual(analysis.built_from(make_catalog()), {"akvasto_prime_set": [{"set": "vasto_prime_set", "count": 2}]})

    def test_parts_of_its_own_make_it_an_ordinary_set(self):
        cat = make_catalog()
        cat["sets"]["akvasto_prime_set"]["parts"].append(part("akvasto_prime_barrel", "Аквасто Прайм: Ствол", "Akvasto Prime Barrel", qty=2))
        self.assertEqual(analysis.built_from(cat), {})

    def test_the_other_weapon_must_be_a_set_of_the_catalogue(self):
        cat = make_catalog()
        del cat["sets"]["vasto_prime_set"]
        self.assertEqual(analysis.built_from(cat), {})
        # ...and a blueprint with a link is not enough when the name is not "Ak" + that of another set
        cat = make_catalog()
        slim = cat["sets"]["akstiletto_prime_set"]
        slim["parts"] = [p for p in slim["parts"] if p["slug"] in ("akstiletto_prime_blueprint", "akstiletto_prime_link")]
        self.assertEqual(list(analysis.built_from(cat)), ["akvasto_prime_set"])

    def test_it_goes_by_the_english_names(self):
        # the catalogue is built in the language of the interface: only the English names stay the same
        cat = make_catalog()
        for st in cat["sets"].values():
            st["title"] = "套装 " + st["slug"]
            for p in st["parts"]:
                p["name"] = p["label"] = "部件 " + p["slug"]
        cat["sets"]["akvasto_prime_set"]["title_en"] = "AKVASTO Prime"
        self.assertEqual(analysis.built_from(cat), {"akvasto_prime_set": [{"set": "vasto_prime_set", "count": 2}]})


# --------------------------------------------------------------------------- what the page is told
class OnThePage(unittest.TestCase):
    def setUp(self):
        clean()
        self.cat = catalog()

    def tearDown(self):
        clean()

    def overview(self, orders=None):
        return server.overview(state(self.cat, Market(orders or {})))

    def test_both_ends_of_the_recipe_are_named(self):
        links = server.foundry_links(self.cat, {})
        self.assertEqual(links, {"akvasto_prime_set": {"built_from": [{**TWO_VASTO, "ready": 0}], "used_in": []},
                                 "vasto_prime_set": {"built_from": [], "used_in": [INTO_AKVASTO]}})

    def test_ready_is_what_the_parts_in_the_inventory_are_enough_for(self):
        def ready(items):
            return server.foundry_links(self.cat, items)["akvasto_prime_set"]["built_from"][0]["ready"]

        self.assertEqual(ready({"vasto_prime_blueprint": 5, "vasto_prime_barrel": 5}), 0)        # no receiver: not one
        self.assertEqual(ready({"vasto_prime_blueprint": 2, "vasto_prime_barrel": 1, "vasto_prime_receiver": 4}), 1)
        self.assertEqual(ready({"vasto_prime_blueprint": 3, "vasto_prime_barrel": 2, "vasto_prime_receiver": 2}), 2)
        self.assertEqual(ready({**AKVASTO}), 0)                # the parts of the weapon itself do not count

    def test_the_set_is_counted_and_priced_as_the_market_trades_it(self):
        # a blueprint and a link are a full set to sell, whatever the Foundry wants on top of them
        put({**AKVASTO, "vasto_prime_blueprint": 1, "vasto_prime_barrel": 1, "mirage_prime_blueprint": 1})
        data = self.overview({"vasto_prime_set": sell(order("V", 30)), "vasto_prime_receiver": sell(order("R", 7))})
        self.assertEqual(([r["slug"] for r in data["complete"]], [r["slug"] for r in data["partial"]]),
                         (["akvasto_prime_set"], ["vasto_prime_set", "mirage_prime_set"]))
        dual, base, plain = data["complete"][0], data["partial"][0], data["partial"][1]
        self.assertEqual((dual["complete"], dual["missing_count"], dual["total_kinds"]), (1, 2, 2))
        self.assertEqual((dual["built_from"], dual["used_in"]), ([{**TWO_VASTO, "ready": 0}], []))
        self.assertEqual((base["built_from"], base["used_in"]), ([], [INTO_AKVASTO]))
        self.assertEqual((base["plan"]["buy"], base["plan"]["profit"]), (7, 23))                  # the sums are as they were
        self.assertEqual((plain["built_from"], plain["used_in"]), ([], []))

    def test_a_started_set_and_a_goal_say_it_too(self):
        put({"akvasto_prime_blueprint": 1, "vasto_prime_blueprint": 1, "vasto_prime_barrel": 1, "vasto_prime_receiver": 1})
        data = self.overview({"akvasto_prime_link": sell(order("L", 12)), "akvasto_prime_set": sell(order("S", 29))})
        row, = data["partial"]
        self.assertEqual((row["slug"], row["missing_count"], row["built_from"]), ("akvasto_prime_set", 1, [{**TWO_VASTO, "ready": 1}]))
        self.assertEqual((row["plan"]["buy"], row["plan"]["set_price"], row["plan"]["profit"]), (12, 29, 17))
        self.assertEqual(data["complete"][0]["used_in"], [INTO_AKVASTO])
        # a goal for a set with a full copy already: its own row among the goals
        put({**AKVASTO})
        goals.set_goal("akvasto_prime_set", 2, "", self.cat, inventory.load()["items"])
        data = self.overview()
        self.assertEqual([(r["slug"], r["target"], r["built_from"]) for r in data["goal_sets"]],
                         [("akvasto_prime_set", 2, [{**TWO_VASTO, "ready": 0}])])
        self.assertEqual(data["complete"][0]["built_from"], [{**TWO_VASTO, "ready": 0}])

    def test_a_goal_tried_on_says_it_before_it_is_written_down(self):
        put({"vasto_prime_blueprint": 2, "vasto_prime_barrel": 2, "vasto_prime_receiver": 2})
        got = server.goal_preview(state(self.cat, Market({})), "akvasto_prime_set", 1)
        self.assertEqual((got["set"]["built_from"], got["set"]["used_in"]), ([{**TWO_VASTO, "ready": 2}], []))
        self.assertEqual(server.goal_preview(state(self.cat, Market({})), "mirage_prime_set", 1)["set"]["built_from"], [])

    def test_the_collection_does_not_call_such_a_set_a_weapon(self):
        put({**AKVASTO})
        rows = {r["slug"]: r for r in server.collection(SimpleNamespace(catalog=self.cat))["sets"]}
        self.assertEqual((rows["akvasto_prime_set"]["complete"], rows["akvasto_prime_set"]["built_from"]), (1, [{**TWO_VASTO, "ready": 0}]))
        self.assertEqual({slug: r["built_from"] for slug, r in rows.items() if slug != "akvasto_prime_set"},
                         {"mirage_prime_set": [], "akstiletto_prime_set": [], "vasto_prime_set": [], "kavasa_prime_kubrow_collar_set": []})


if __name__ == "__main__":
    unittest.main()
