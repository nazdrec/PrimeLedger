"""Offline tests of the goals on the "almost complete" tab: "I want this many full copies of a set",
what the missing parts cost and what the finished sets sell for.  No network, no real inventory.

    python -m unittest discover -s tests -v
"""
from __future__ import annotations

import unittest
from types import SimpleNamespace

import test_core  # noqa: F401  (first: it points the app at throw-away folders)
from test_core import make_catalog
from test_features import clean_data, order, put

from primesets import analysis, demo, goals, inventory, server  # noqa: E402
from primesets.wfm import FetchError  # noqa: E402

MIRAGE = ("mirage_prime_blueprint", "mirage_prime_chassis_blueprint", "mirage_prime_neuroptics_blueprint",
          "mirage_prime_systems_blueprint")


def catalog():
    cat = make_catalog()
    for st in cat["sets"].values():
        st["vault"] = {"state": "vaulted", "vaulted_parts": len(st["parts"]), "total_parts": len(st["parts"])}
    return cat


def clean():
    clean_data()
    if goals.GOALS_FILE.exists():
        goals.GOALS_FILE.unlink()


class Market:
    """A market that answers from a table and writes down what it was asked."""

    def __init__(self, orders=None, remembered=None):
        self.orders = orders or {}
        self.remembered = dict(remembered if remembered is not None else self.orders)
        self.asked = []

    def top_orders(self, slug, force=False):
        self.asked.append((slug, force))
        if slug not in self.orders:
            raise FetchError("the market did not answer")
        self.remembered[slug] = self.orders[slug]
        return self.orders[slug], {"fetched_at": 1700000000.0 + len(self.asked), "stale": False}

    def top_orders_cached(self, slug):
        return (self.remembered[slug], 1700000000.0) if slug in self.remembered else None

    def counters(self):
        return {"requests": len(self.asked)}


def state(cat, market):
    return SimpleNamespace(catalog=cat, wfm=market, update={"state": "off"},
                           catalog_status=lambda: {"ready": True, "building": False})


def sell(*offers):
    return {"sell": list(offers), "buy": []}


# --------------------------------------------------------------------------- what is written down
class GoalsFile(unittest.TestCase):
    def setUp(self):
        clean()
        self.cat = catalog()
        put({slug: 1 for slug in MIRAGE})                       # one full Mirage Prime

    def tearDown(self):
        clean()

    def items(self):
        return inventory.load()["items"]

    def test_a_goal_is_a_set_a_number_and_a_remark(self):
        goals.set_goal("mirage_prime_set", "4", "  на  продажу \n в выходные ", self.cat, self.items())
        got = goals.load()["goals"]
        self.assertEqual((got["mirage_prime_set"]["target"], got["mirage_prime_set"]["note"]), (4, "на продажу в выходные"))
        made = got["mirage_prime_set"]["created_at"]
        goals.set_goal("mirage_prime_set", 3, "x" * 500, self.cat, self.items())             # changed, not written anew
        got = goals.load()["goals"]["mirage_prime_set"]
        self.assertEqual((got["target"], len(got["note"]), got["created_at"]), (3, goals.MAX_NOTE, made))
        goals.remove("mirage_prime_set")
        goals.remove("mirage_prime_set")                        # nothing to take off: not an error
        self.assertEqual(goals.load()["goals"], {})

    def test_a_goal_must_ask_for_more_than_there_is(self):
        for slug, target in (("no_such_set", 2), ("mirage_prime_set", 0), ("mirage_prime_set", 100), ("mirage_prime_set", "many"),
                             ("mirage_prime_set", None), ("mirage_prime_set", 1)):           # one copy is there already
            with self.assertRaises(ValueError, msg=(slug, target)):
                goals.set_goal(slug, target, "", self.cat, self.items())
        self.assertEqual(goals.load()["goals"], {})
        goals.set_goal("vasto_prime_set", 1, "", self.cat, self.items())                     # none of it yet: one is a goal
        self.assertEqual(goals.load()["goals"]["vasto_prime_set"]["target"], 1)

    def test_a_broken_file_is_no_goals(self):
        goals.GOALS_FILE.parent.mkdir(parents=True, exist_ok=True)
        goals.GOALS_FILE.write_text('{"goals": {"mirage_prime_set": {"target": 3}, "../x": {"target": 2}, '
                                    '"vasto_prime_set": {"target": true}, "akvasto_prime_set": "two"}}', encoding="utf-8")
        self.assertEqual(list(goals.load()["goals"]), ["mirage_prime_set"])
        goals.GOALS_FILE.write_text("not json", encoding="utf-8")
        self.assertEqual(goals.load()["goals"], {})

    def test_a_reached_goal_is_taken_off(self):
        goals.set_goal("mirage_prime_set", 2, "", self.cat, self.items())
        goals.set_goal("vasto_prime_set", 1, "", self.cat, self.items())
        self.assertEqual(goals.settle(self.cat, self.items()), [])
        put({slug: 2 for slug in MIRAGE})
        self.assertEqual(goals.settle(self.cat, self.items()), [{"slug": "mirage_prime_set", "title": "Мираж Прайм", "target": 2}])
        self.assertEqual(list(goals.load()["goals"]), ["vasto_prime_set"])
        self.assertEqual(goals.settle(self.cat, self.items()), [])                           # told once
        put({})                                                 # the sets are sold: the goal does not come back
        self.assertEqual(list(goals.load()["goals"]), ["vasto_prime_set"])

    def test_the_example_has_a_goal_of_its_own_and_takes_no_changes(self):
        goals.set_goal("mirage_prime_set", 3, "", self.cat, self.items())
        demo.switch(True)
        try:
            self.assertEqual({slug: g["target"] for slug, g in goals.load()["goals"].items()}, demo.GOALS)
            with self.assertRaises(ValueError):
                goals.set_goal("mirage_prime_set", 5, "", self.cat, {})
            with self.assertRaises(ValueError):
                goals.remove("mirage_prime_set")
            self.assertEqual(goals.settle(self.cat, {slug: 9 for slug in MIRAGE}), [])
        finally:
            demo.switch(False)
        self.assertEqual(goals.load()["goals"]["mirage_prime_set"]["target"], 3)             # the user's own is as it was


# --------------------------------------------------------------------------- the arithmetic
class Counting(unittest.TestCase):
    def test_what_is_missing_is_counted_up_to_the_goal(self):
        st = catalog()["sets"]["akstiletto_prime_set"]          # blueprint, two barrels, two receivers, link
        have = {"akstiletto_prime_blueprint": 3, "akstiletto_prime_barrel": 2, "akstiletto_prime_receiver": 5,
                "akstiletto_prime_link": 1}
        plain = analysis.set_progress(st, have)
        self.assertEqual((plain["complete"], plain["target"], plain["missing"]),
                         (1, 2, [{"slug": "akstiletto_prime_barrel", "count": 2}, {"slug": "akstiletto_prime_link", "count": 1}]))
        aimed = analysis.set_progress(st, have, 3)
        self.assertEqual((aimed["complete"], aimed["target"]), (1, 3))
        self.assertEqual(aimed["missing"], [{"slug": "akstiletto_prime_barrel", "count": 4}, {"slug": "akstiletto_prime_receiver", "count": 1},
                                            {"slug": "akstiletto_prime_link", "count": 2}])
        for reached in (1, 0, None):                            # a goal already reached counts as "one more"
            self.assertEqual(analysis.set_progress(st, have, reached)["missing"], plain["missing"])
        self.assertEqual(aimed["spare"], plain["spare"])        # what is left over does not depend on the goal

    def test_several_of_a_part_cost_what_the_cheapest_of_them_cost(self):
        top = sell(order("Dear", 30), order("Away", 5, "online", 9), order("Cheap", 12, quantity=2), order("Mid", 15))
        self.assertEqual(analysis.buy_cost(top, 1), {"total": 12, "exact": True, "price": 12})
        self.assertEqual(analysis.buy_cost(top, 2), {"total": 24, "exact": True, "price": 12})
        self.assertEqual(analysis.buy_cost(top, 3), {"total": 39, "exact": True, "price": 12})
        self.assertEqual(analysis.buy_cost(top, 4), {"total": 69, "exact": True, "price": 12})
        # more than the offers hold: the rest at the dearest price seen, and the sum is an estimate
        self.assertEqual(analysis.buy_cost(top, 6), {"total": 129, "exact": False, "price": 12})
        self.assertEqual(analysis.buy_cost(top, 0), {"total": 0, "exact": True, "price": 12})

    def test_nobody_in_the_game_sells_it(self):
        away = sell(order("Away", 5, "online", 9), order("Site", 7, "online"))
        self.assertEqual(analysis.buy_cost(away, 3), {"total": 15, "exact": False, "price": 5})
        self.assertEqual(analysis.buy_cost(sell(), 2), {"total": None, "exact": False, "price": None})
        self.assertEqual(analysis.buy_cost({}, 2), {"total": None, "exact": False, "price": None})


# --------------------------------------------------------------------------- the list of the tab
class AlmostComplete(unittest.TestCase):
    def setUp(self):
        clean()
        self.cat = catalog()
        # Mirage: a blueprint and a neuroptics for four sets, a chassis and a systems for one -- one full set
        put({"mirage_prime_blueprint": 4, "mirage_prime_neuroptics_blueprint": 4, "mirage_prime_chassis_blueprint": 1,
             "mirage_prime_systems_blueprint": 1, "vasto_prime_blueprint": 1, "vasto_prime_barrel": 1})
        self.orders = {
            "mirage_prime_set": sell(order("S1", 50), order("S2", 55)),
            "mirage_prime_chassis_blueprint": sell(order("C1", 19), order("C2", 25), order("C3", 25)),
            "mirage_prime_systems_blueprint": sell(order("Y1", 8), order("Y2", 9, quantity=2)),
            "vasto_prime_set": sell(order("V", 30)),
            "vasto_prime_receiver": sell(order("R", 7)),
        }

    def tearDown(self):
        clean()

    def overview(self, market=None):
        return server.overview(state(self.cat, market or Market(self.orders)))

    def test_every_row_says_what_to_spend_and_what_the_set_gives(self):
        market = Market(self.orders)
        data = self.overview(market)
        self.assertEqual(market.asked, [], "the list is built from what is remembered: nothing is asked")
        self.assertEqual(([r["slug"] for r in data["complete"]], [r["slug"] for r in data["partial"]], data["goal_sets"]),
                         (["mirage_prime_set"], ["vasto_prime_set"], []))
        vasto = data["partial"][0]
        self.assertEqual((vasto["goal"], vasto["target"], vasto["missing_count"]), (None, 1, 1))
        plan = vasto["plan"]
        self.assertEqual((plan["target"], plan["new"], plan["units"], plan["kinds"], plan["asked"], plan["priced"]), (1, 1, 1, 1, 1, 1))
        self.assertEqual((plan["buy"], plan["exact"], plan["set_price"], plan["sets_value"], plan["new_value"], plan["profit"]),
                         (7, True, 30, 30, 30, 23))
        self.assertEqual((plan["oldest_at"], plan["ttl_orders"]), (1700000000.0, server.config.TTL_TOP_ORDERS))
        self.assertNotIn("plan", data["complete"][0])

    def test_a_row_the_market_was_never_asked_about(self):
        plan = self.overview(Market({}))["partial"][0]["plan"]
        self.assertEqual((plan["buy"], plan["asked"], plan["priced"], plan["set_price"], plan["sets_value"], plan["profit"],
                          plan["oldest_at"]), (None, 0, 0, None, None, None, None))
        # asked, and nobody sells the part: no sum either, but that is another thing to say
        plan = self.overview(Market({"vasto_prime_receiver": sell(), "vasto_prime_set": sell(order("V", 30))}))["partial"][0]["plan"]
        self.assertEqual((plan["buy"], plan["asked"], plan["priced"], plan["sets_value"], plan["profit"]), (None, 1, 0, 30, None))

    def test_a_goal_for_a_set_that_is_complete_stands_on_the_tab(self):
        goals.set_goal("mirage_prime_set", 4, "на продажу", self.cat, inventory.load()["items"])
        data = self.overview()
        self.assertEqual(([r["slug"] for r in data["complete"]], [r["slug"] for r in data["partial"]],
                          [r["slug"] for r in data["goal_sets"]]), (["mirage_prime_set"], ["vasto_prime_set"], ["mirage_prime_set"]))
        self.assertEqual(data["complete"][0]["goal"], {"target": 4, "note": "на продажу"})
        row = data["goal_sets"][0]
        self.assertEqual((row["complete"], row["target"], row["goal"]["target"], row["missing_count"], row["missing_kinds"]), (1, 4, 4, 6, 2))
        self.assertEqual({p["slug"]: p["missing"] for p in row["parts"]},
                         {"mirage_prime_blueprint": 0, "mirage_prime_chassis_blueprint": 3, "mirage_prime_neuroptics_blueprint": 0,
                          "mirage_prime_systems_blueprint": 3})
        plan = row["plan"]
        # three chassis: 19 + 25 + 25; three systems: 8 + 9 + 9 -- not three times the lowest price
        self.assertEqual((plan["target"], plan["new"], plan["units"], plan["buy"], plan["exact"]), (4, 3, 6, 95, True))
        self.assertEqual((plan["set_price"], plan["sets_value"], plan["new_value"], plan["profit"]), (50, 200, 150, 55))
        self.assertEqual(data["goals_reached"], [])

    def test_a_goal_for_a_set_that_is_not_complete_stays_in_its_row(self):
        goals.set_goal("vasto_prime_set", 2, "", self.cat, inventory.load()["items"])
        data = self.overview()
        self.assertEqual(data["goal_sets"], [])
        row = data["partial"][0]
        self.assertEqual((row["slug"], row["target"], row["missing_count"]), ("vasto_prime_set", 2, 4))   # 1 + 1 + 2 receivers
        self.assertEqual((row["plan"]["new"], row["plan"]["units"], row["plan"]["buy"]), (2, 4, None))     # two of its parts were never asked about

    def test_a_goal_for_a_set_with_no_part_yet(self):
        goals.set_goal("akvasto_prime_set", 1, "", self.cat, inventory.load()["items"])
        data = self.overview()
        row, = data["goal_sets"]
        self.assertEqual((row["slug"], row["complete"], row["owned_kinds"], row["missing_count"]), ("akvasto_prime_set", 0, 0, 2))

    def test_a_reached_goal_is_told_about_once_and_gone(self):
        goals.set_goal("mirage_prime_set", 2, "", self.cat, inventory.load()["items"])
        inventory.change({"mirage_prime_chassis_blueprint": 1, "mirage_prime_systems_blueprint": 1}, self.cat, kind="purchase")
        data = self.overview()
        self.assertEqual(data["goals_reached"], [{"slug": "mirage_prime_set", "title": "Мираж Прайм", "target": 2}])
        self.assertEqual((data["goal_sets"], data["complete"][0]["goal"], data["complete"][0]["complete"]), ([], None, 2))
        self.assertEqual(self.overview()["goals_reached"], [])
        self.assertEqual(goals.load()["goals"], {})

    def test_a_goal_for_a_set_the_catalogue_has_lost_is_kept_and_not_shown(self):
        goals.set_goal("mirage_prime_set", 3, "", self.cat, inventory.load()["items"])
        fewer = catalog()
        del fewer["sets"]["mirage_prime_set"]
        data = server.overview(state(fewer, Market(self.orders)))
        self.assertEqual((data["goal_sets"], data["goals_reached"]), ([], []))
        self.assertEqual(list(goals.load()["goals"]), ["mirage_prime_set"])


# --------------------------------------------------------------------------- the market, asked about a goal
class AskingAboutAGoal(unittest.TestCase):
    def setUp(self):
        clean()
        self.cat = catalog()
        put({"mirage_prime_blueprint": 4, "mirage_prime_neuroptics_blueprint": 4, "mirage_prime_chassis_blueprint": 1,
             "mirage_prime_systems_blueprint": 1})
        self.orders = {
            "mirage_prime_set": sell(order("S1", 50)),
            "mirage_prime_chassis_blueprint": sell(order("C1", 19), order("C2", 25), order("C3", 25)),
            "mirage_prime_systems_blueprint": sell(order("Y1", 8), order("Y2", 9, quantity=2)),
        }

    def tearDown(self):
        clean()

    def test_the_parts_of_a_goal_are_asked_about_with_the_set(self):
        goals.set_goal("mirage_prime_set", 4, "", self.cat, inventory.load()["items"])
        market = Market(self.orders, remembered={})
        got = server.parts_market(state(self.cat, market), "mirage_prime_set", True, "missing")
        # the two parts that are missing, asked anew; the set itself is never forced
        self.assertEqual(market.asked, [("mirage_prime_chassis_blueprint", True), ("mirage_prime_systems_blueprint", True),
                                        ("mirage_prime_set", False)])
        self.assertEqual([(r["slug"], r["units"], r["price"], r["cost"], r["exact"]) for r in got["parts"]],
                         [("mirage_prime_chassis_blueprint", 3, 19, 69, True), ("mirage_prime_systems_blueprint", 3, 8, 26, True)])
        self.assertEqual((got["target"], got["total"]), (4, 95))
        self.assertEqual((got["plan"]["buy"], got["plan"]["sets_value"], got["plan"]["new_value"], got["plan"]["profit"]), (95, 200, 150, 55))
        # the sellers are asked for as many as they have of what is still needed
        self.assertEqual([(s["user"], s["count"]) for s in got["parts"][1]["sellers"]], [("Y1", 1), ("Y2", 2)])
        self.assertTrue(got["parts"][1]["sellers"][1]["message"].endswith("(x2, via PrimeLedger)"))

    def test_without_a_goal_it_is_the_next_copy(self):
        market = Market(self.orders)
        got = server.parts_market(state(self.cat, market), "mirage_prime_set", False, "missing")
        self.assertEqual([(r["slug"], r["units"], r["cost"]) for r in got["parts"]],
                         [("mirage_prime_chassis_blueprint", 1, 19), ("mirage_prime_systems_blueprint", 1, 8)])
        self.assertEqual((got["target"], got["total"], got["plan"]["new"], got["plan"]["profit"]), (2, 27, 1, 23))

    def test_the_other_scopes_know_nothing_of_goals(self):
        goals.set_goal("mirage_prime_set", 4, "", self.cat, inventory.load()["items"])
        orders = {**self.orders, "mirage_prime_blueprint": sell(order("B", 5)), "mirage_prime_neuroptics_blueprint": sell(order("N", 6))}
        market = Market(orders)
        got = server.parts_market(state(self.cat, market), "mirage_prime_set", False, "all")
        self.assertEqual((len(got["parts"]), got["total"], "plan" in got, "target" in got), (4, 5 + 19 + 6 + 8, False, False))
        self.assertNotIn(("mirage_prime_set", False), market.asked)
        spare = server.parts_market(state(self.cat, market), "mirage_prime_set", False, "spare")
        self.assertEqual([(r["slug"], r["units"]) for r in spare["parts"]],
                         [("mirage_prime_blueprint", 3), ("mirage_prime_neuroptics_blueprint", 3)])

    def test_a_goal_is_tried_on_before_it_is_written_down(self):
        market = Market(self.orders)
        got = server.goal_preview(state(self.cat, market), "mirage_prime_set", 3)
        self.assertEqual(goals.load()["goals"], {}, "nothing is written by looking")
        self.assertEqual((got["set"]["complete"], got["set"]["target"], got["set"]["goal"], got["market"]["target"]), (1, 3, None, 3))
        self.assertEqual({p["slug"]: p["missing"] for p in got["set"]["parts"] if p["missing"]},
                         {"mirage_prime_chassis_blueprint": 2, "mirage_prime_systems_blueprint": 2})
        self.assertEqual((got["market"]["total"], got["market"]["plan"]["sets_value"], got["market"]["plan"]["profit"]), (19 + 25 + 8 + 9, 150, 39))
        # a number that is not more than what is there, or a silly one: the nearest sensible goal
        self.assertEqual(server.goal_preview(state(self.cat, market), "mirage_prime_set", 0)["market"]["target"], 2)
        self.assertEqual(server.goal_preview(state(self.cat, market), "mirage_prime_set", 500)["market"]["target"], goals.MAX_TARGET)
        with self.assertRaises(KeyError):
            server.goal_preview(state(self.cat, market), "no_such_set", 2)

    def test_the_market_that_does_not_answer_leaves_the_sums_open(self):
        goals.set_goal("mirage_prime_set", 4, "", self.cat, inventory.load()["items"])
        market = Market({})
        got = server.parts_market(state(self.cat, market), "mirage_prime_set", False, "missing")
        self.assertEqual((got["total"], len(got["errors"]), got["plan"]["buy"], got["plan"]["profit"]), (None, 3, None, None))


if __name__ == "__main__":
    unittest.main()
