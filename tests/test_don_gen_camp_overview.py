# -*- coding: utf-8 -*-
from __future__ import unicode_literals
import copy
import os
import sys
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "don_gen"))
import dg_map
import dg_rpg


class CampOverviewTests(unittest.TestCase):
    def setUp(self):
        self.state = dg_rpg.new_game(u"Игорь", 18, 30, camp_life=True)

    def test_positions_match_engine_and_never_mutate_save(self):
        for state in (self.state, dg_rpg.new_game(u"Игорь", 18, 30)):
            before = copy.deepcopy(state)
            groups = dg_map.people_by_location(state)
            self.assertEqual(state, before)
            positions = dict((who, row["place"])
                             for row in groups for who, name in row["people"])
            expected = dict((who, dg_rpg.where_is(copy.deepcopy(state), who))
                            for who in dg_rpg.NPC_NAMES)
            self.assertEqual(positions, dict((who, place) for who, place
                              in expected.items() if place in dg_rpg.PLACE_NAMES))

    def test_search_and_known_only(self):
        self.state["met"] = ["mi"]
        rows = dg_map.people_by_location(self.state, u"  МИКУ ", True)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["people"], [("mi", u"Мику")])
        self.assertEqual(dg_map.people_by_location(self.state, u"Славя", True), [])
        title = rows[0]["title"]
        result = dg_map.people_by_location(self.state, title)
        self.assertTrue(result)
        self.assertTrue(all(title.lower() in r["title"].lower() for r in result))

    def test_secret_and_finished_shift(self):
        self.assertFalse(any(who == "uv" for row in dg_map.people_by_location(self.state)
                             for who, name in row["people"]))
        self.state["finished"] = True
        self.assertEqual(dg_map.people_by_location(self.state), [])

    def test_current_location_first(self):
        first = dg_map.people_by_location(self.state)[-1]["place"]
        self.state["place"] = first
        self.assertEqual(dg_map.people_by_location(self.state)[0]["place"], first)

    def test_screen_return_contract(self):
        with open(os.path.join(ROOT, "don_gen", "dg_rpg.rpy"), "rb") as f:
            script = f.read().decode("utf-8")
        self.assertIn('action Return(("people", None))', script)
        self.assertIn("call screen dg_rpg_people", script)
        self.assertIn('action Return(("go", row["place"]))', script)
        self.assertIn('while isinstance(dg_map_result, tuple) and len(dg_map_result) == 2', script)


if __name__ == "__main__":
    unittest.main()
