import unittest

from parlay_optimizer import best_automatic_parlay


def _pick(event_id, market, probability, odds, *, strict=True):
    return {
        "event_id": event_id,
        "game": event_id + " game",
        "market": market,
        "side": "home",
        "line": None,
        "selection": market + " " + event_id,
        "bookmaker": "Book A",
        "odds": odds,
        "probability": probability,
        "passes_strict_filters": strict,
        "edge_percentage_points": 4.0,
        "expected_value_per_unit": probability * odds - 1.0,
        "market_consensus_bookmakers": 2,
        "quote_age_max_seconds": 30.0,
        "push_probability": 0.0,
        "score": 1.0,
    }


class AutomaticParlayOptimizerTests(unittest.TestCase):
    def test_optimizer_keeps_higher_price_alternatives_per_event(self):
        picks = [
            _pick("event-1", "moneyline", 0.90, 1.15),
            _pick("event-1", "spread", 0.82, 2.00),
            _pick("event-2", "moneyline", 0.90, 1.15),
            _pick("event-2", "spread", 0.82, 2.00),
        ]

        result, search = best_automatic_parlay(picks, 4.00)

        self.assertIsNotNone(result)
        self.assertAlmostEqual(result["combined_odds"], 4.00, places=6)
        self.assertAlmostEqual(result["estimated_hit_probability"], 0.82 ** 2, places=6)
        self.assertEqual(len(result["legs"]), 2)
        self.assertEqual(len({leg["event_id"] for leg in result["legs"]}), 2)
        self.assertTrue(all(leg["market"] == "spread" for leg in result["legs"]))
        self.assertEqual(result["bookmaker"], "Book A")
        self.assertAlmostEqual(result["minimum_joint_probability"] or 0.0, 0.0)
        self.assertGreaterEqual(search["alternative_selections_considered"], 4)

    def test_optimizer_never_uses_candidate_that_fails_strict_filters(self):
        picks = [_pick("event-1", "moneyline", 0.99, 4.00, strict=False)]
        result, search = best_automatic_parlay(picks, 4.00)
        self.assertIsNone(result)
        self.assertEqual(search["strict_candidate_selections"], 0)

    def test_optimizer_never_combines_two_markets_from_the_same_event(self):
        picks = [
            _pick("event-1", "moneyline", 0.95, 2.00),
            _pick("event-1", "spread", 0.94, 2.00),
            _pick("event-2", "moneyline", 0.80, 2.00),
        ]
        result, _ = best_automatic_parlay(picks, 4.00)
        self.assertIsNotNone(result)
        self.assertEqual(len(result["legs"]), 2)
        self.assertEqual(len({leg["event_id"] for leg in result["legs"]}), 2)
        self.assertEqual({leg["event_id"] for leg in result["legs"]}, {"event-1", "event-2"})

    def test_required_legs_returns_exactly_three_distinct_events(self):
        picks = [
            _pick("event-1", "moneyline", 0.90, 1.5874),
            _pick("event-2", "moneyline", 0.90, 1.5874),
            _pick("event-3", "moneyline", 0.90, 1.5874),
        ]
        result, search = best_automatic_parlay(picks, 4.00, required_legs=3)
        self.assertIsNotNone(result)
        self.assertEqual(len(result["legs"]), 3)
        self.assertEqual(len({leg["event_id"] for leg in result["legs"]}), 3)
        self.assertEqual(search["required_legs"], 3)

    def test_required_three_legs_does_not_fall_back_to_two(self):
        picks = [
            _pick("event-1", "moneyline", 0.90, 2.00),
            _pick("event-2", "moneyline", 0.90, 2.00),
        ]
        result, _ = best_automatic_parlay(picks, 4.00, required_legs=3)
        self.assertIsNone(result)


if __name__ == "__main__":
    unittest.main()
