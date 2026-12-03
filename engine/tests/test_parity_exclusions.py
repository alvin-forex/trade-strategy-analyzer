"""Tests for engine/parity_exclusions.py.

Two things are being locked down:

1. The lattice test must accept a genuine k/N lattice and reject a value that is
   off-lattice by more than the 2dp bound.
2. `exact_leg_sum` must never report "no solution" when it merely hit the node
   cap -- that conflation is exactly how a capped search gets misreported as a
   proof. Every negative claim in the report depends on this.
"""
import random
import unittest

from engine.parity_exclusions import (build_legs, exact_leg_sum, lattice_n,
                                      lattice_residual, summarise)


class LatticeTests(unittest.TestCase):
    def test_k_over_n_lattice_has_zero_residual(self):
        values = [k / 7.0 for k in range(0, 10)]
        self.assertEqual(lattice_residual(values, 7), 0.0)

    def test_rounded_k_over_n_is_within_bound(self):
        values = [round(k / 7.0, 2) for k in range(0, 10)]
        self.assertLessEqual(lattice_residual(values, 7), 0.005 * 7)

    def test_off_lattice_value_is_rejected(self):
        # 2.44 x 7 = 17.08 -> residual 0.08, well past the 0.005*7 = 0.035 bound
        ranked = lattice_n([2.44], candidates=[7])
        self.assertFalse(ranked[0][2])

    def test_lattice_n_ranks_the_true_denominator_first(self):
        # the measured B1 CAD column (k/7 to 2dp)
        cad = [2.43, 1.86, 2.14, 2.43, 2.71, 1.86, 2.29, 3.00, 4.57, 4.29,
               3.86, 4.00, 3.00, 2.71, 2.86, 2.14, 2.14, 1.86, 2.14, 1.43]
        ranked = lattice_n(cad, candidates=[5, 6, 7, 8])
        self.assertEqual(ranked[0][0], 7)
        self.assertTrue(ranked[0][2])

    def test_boundary_is_inclusive(self):
        # exactly at the bound must pass (<=, not <): 0.04 == 0.005*8
        values = [0.04 / 8.0 + 1.0]
        ranked = lattice_n(values, candidates=[8])
        self.assertTrue(ranked[0][2])

    def test_empty_values_do_not_crash(self):
        self.assertEqual(lattice_residual([], 7), 0.0)


class BuildLegsTests(unittest.TestCase):
    def test_base_and_quote_legs_are_complementary(self):
        u = {"EURUSD": [0, 3, 9]}
        legs = build_legs(u, c=9)
        self.assertEqual(len(legs), 2)
        base = [lg for lg in legs if lg[1] == "base"][0]
        quote = [lg for lg in legs if lg[1] == "quote"][0]
        self.assertEqual(base[2], (0, 3, 9))
        self.assertEqual(quote[2], (9, 6, 0))

    def test_instrument_with_missing_value_is_dropped_entirely(self):
        u = {"EURUSD": [0, 3, 9], "GBPUSD": [1, None, 2]}
        legs = build_legs(u, c=9)
        self.assertEqual([lg[0] for lg in legs], ["EURUSD", "EURUSD"])

    def test_legs_are_sorted_for_determinism(self):
        u = {"USDJPY": [1], "AUDCAD": [2], "EURUSD": [3]}
        legs = build_legs(u, c=9)
        self.assertEqual([lg[0] for lg in legs],
                         ["AUDCAD", "AUDCAD", "EURUSD", "EURUSD",
                          "USDJPY", "USDJPY"])


class ExactLegSumTests(unittest.TestCase):
    def test_finds_a_planted_two_leg_sum(self):
        legacy = build_legs({"A": [1, 2, 3], "B": [4, 5, 6], "C": [0, 0, 1]},
                            c=9)
        obs = [lg for lg in legacy if lg[0] == "A" and lg[1] == "base"][0][2]
        obs2 = [lg for lg in legacy if lg[0] == "B" and lg[1] == "quote"][0][2]
        want = tuple(a + b for a, b in zip(obs, obs2))
        res = exact_leg_sum(legacy, 2, want)
        self.assertTrue(res["solutions"])
        self.assertTrue(res["exhaustive"])

    def test_control_at_seven_legs_recovers_the_planted_set(self):
        # Mirror the real k=7 control (33 instruments -> 66 legs, 20 timestamps).
        # Randomised with a fixed seed because the real fixture is not in the repo;
        # `limit` is high because a random target can admit several solutions and
        # the planted one need not be the first found -- the assertion is that it
        # IS found, which is what validates the prune.
        rng = random.Random(11)
        insts = {"P%02d" % i: [rng.randrange(0, 10) for _ in range(20)]
                 for i in range(33)}
        legs = build_legs(insts, c=9)
        idx, seen = [], set()
        for n, lg in enumerate(legs):
            if lg[0] in seen:
                continue
            seen.add(lg[0])
            idx.append(n)
            if len(idx) == 7:
                break
        obs = tuple(sum(legs[i][2][t] for i in idx) for t in range(20))
        res = exact_leg_sum(legs, 7, obs, limit=200)
        found = [sorted(s) for s in res["solutions"]]
        self.assertIn(sorted(idx), found)
        self.assertTrue(res["exhaustive"])

    def test_impossible_target_reports_exhaustive_no_solution(self):
        legs = build_legs({"A": [0, 0], "B": [0, 0]}, c=9)
        res = exact_leg_sum(legs, 2, [1, 1], max_nodes=100000)
        self.assertEqual(res["solutions"], [])
        self.assertTrue(res["exhaustive"])

    def test_node_cap_is_reported_as_not_exhaustive(self):
        # 60 legs, k=8, lazy obs => prune can't fire, cap must trip
        insts = {"P%02d" % i: [5] * 4 for i in range(60)}
        legs = build_legs(insts, c=9)
        res = exact_leg_sum(legs, 8, [40] * 4, max_nodes=500)
        self.assertEqual(res["solutions"], [])
        self.assertFalse(res["exhaustive"])

    def test_summarise_says_not_searched_when_capped(self):
        res = {"solutions": [], "nodes": 500, "exhaustive": False}
        text = summarise(res, "CAD")
        self.assertIn("未搜完", text)
        self.assertNotIn("冇解", text)

    def test_summarise_says_no_solution_when_exhaustive(self):
        res = {"solutions": [], "nodes": 12, "exhaustive": True}
        self.assertIn("冇解", summarise(res, "CAD"))

    def test_k_zero_matches_only_all_zero_obs(self):
        legs = build_legs({"A": [0, 0]}, c=9)
        self.assertTrue(exact_leg_sum(legs, 0, [0, 0])["solutions"])
        self.assertFalse(exact_leg_sum(legs, 0, [1, 0])["solutions"])

    def test_mismatched_obs_length_is_rejected(self):
        legs = build_legs({"A": [0, 1]}, c=9)
        with self.assertRaises(ValueError):
            exact_leg_sum(legs, 1, [0, 1, 2])


if __name__ == "__main__":
    unittest.main()
