"""The rule for "since the last brief" (#204) as a pure function: plain dicts in, items out. Generated data only."""
import unittest

from boersen_agent import changes, changes_text, i18n


def call(action, confidence=60, name=None):
    return {"name": name, "action": action, "confidence": confidence}


def run(**held):
    return {k: dict(v, name=v.get("name") or k) for k, v in held.items()}


def pos(name, value, isin=None, key=None, cash=False):
    return {"key": key or name, "name": name, "isin": isin, "value_eur": value, "cash": cash}


def kinds(items):
    return [(i["kind"], i["key"]) for i in items]


class ActionTests(unittest.TestCase):
    def test_hold_to_sell_is_one_sell_new_and_no_action_item(self):  # criterion 1
        items = changes.compute(run(A=call("HOLD")), run(A=call("SELL")))
        self.assertEqual(items, [{"kind": "sell_new", "key": "A", "name": "A", "from": "HOLD", "to": "SELL"}])

    def test_sell_to_hold_is_one_sell_cleared(self):  # criterion 2
        items = changes.compute(run(A=call("SELL")), run(A=call("HOLD")))
        self.assertEqual(kinds(items), [("sell_cleared", "A")])
        self.assertEqual((items[0]["from"], items[0]["to"]), ("SELL", "HOLD"))

    def test_review_to_reduce_is_an_action_item(self):
        items = changes.compute(run(A=call("REVIEW")), run(A=call("REDUCE")))
        self.assertEqual(kinds(items), [("action", "A")])

    def test_sell_to_reduce_is_a_cleared_sell_not_an_action(self):
        self.assertEqual(kinds(changes.compute(run(A=call("SELL")), run(A=call("REDUCE")))), [("sell_cleared", "A")])

    def test_an_action_change_carries_no_confidence_fields(self):
        item = changes.compute(run(A=call("HOLD", 50)), run(A=call("REDUCE", 90)))[0]
        self.assertEqual(set(item), {"kind", "key", "name", "from", "to"})

    def test_confidence_moves_of_ten_points_or_more_count(self):  # criterion 3
        up = changes.compute(run(A=call("HOLD", 50)), run(A=call("HOLD", 61)))
        self.assertEqual(up, [{"kind": "confidence", "key": "A", "name": "A", "confidence_from": 50,
                               "confidence_to": 61}])
        self.assertEqual(kinds(changes.compute(run(A=call("HOLD", 61)), run(A=call("HOLD", 50)))),
                         [("confidence", "A")])
        self.assertEqual(kinds(changes.compute(run(A=call("HOLD", 50)), run(A=call("HOLD", 60)))),
                         [("confidence", "A")])  # exactly 10 points

    def test_confidence_moves_under_ten_points_give_none(self):
        self.assertEqual(changes.compute(run(A=call("HOLD", 50)), run(A=call("HOLD", 59))), [])
        self.assertEqual(changes.compute(run(A=call("HOLD", 59)), run(A=call("HOLD", 50))), [])

    def test_unknown_confidence_is_no_change(self):
        self.assertEqual(changes.compute(run(A=call("HOLD", None)), run(A=call("HOLD", 90))), [])

    def test_a_changed_action_with_a_big_confidence_move_is_one_action_item(self):
        self.assertEqual(kinds(changes.compute(run(A=call("REVIEW", 40)), run(A=call("REDUCE", 90)))),
                         [("action", "A")])

    def test_a_security_that_is_new_or_gone_is_not_a_change(self):  # criterion 6
        self.assertEqual(changes.compute(run(A=call("HOLD")), run(B=call("SELL"))), [])

    def test_unchanged_calls_give_none(self):
        self.assertEqual(changes.compute(run(A=call("SELL")), run(A=call("SELL"))), [])

    def test_a_call_with_no_action_is_not_compared(self):
        self.assertEqual(changes.compute(run(A=call(None)), run(A=call("SELL"))), [])


class NothingToCompareTests(unittest.TestCase):
    def test_no_earlier_run_gives_nothing(self):  # criterion 7
        self.assertEqual(changes.compute(None, run(A=call("SELL")), [], [], [], []), [])

    def test_no_current_calls_gives_nothing(self):
        self.assertEqual(changes.compute(run(A=call("SELL")), None), [])

    def test_empty_inputs_give_an_empty_list(self):
        self.assertEqual(changes.compute({}, {}), [])
        self.assertEqual(changes.compute({}, {}, [], [], [], []), [])


class SafetyTests(unittest.TestCase):
    def rows(self, **states):
        return [{"key": k, "label": f"Row {k}", "now": v} for k, v in states.items()]

    def compute(self, before, after):
        return changes.compute({}, {}, self.rows(**before), self.rows(**after))

    def test_a_flip_gives_one_item_with_the_rows_label(self):  # criterion 4
        items = self.compute({"r": 1}, {"r": -1})
        self.assertEqual(items, [{"kind": "safety", "key": "r", "name": "Row r", "from": 1, "to": -1}])

    def test_neutral_to_positive_is_a_flip(self):
        self.assertEqual(kinds(self.compute({"r": 0}, {"r": 1})), [("safety", "r")])

    def test_an_unknown_state_on_either_side_is_no_flip(self):
        self.assertEqual(self.compute({"r": None}, {"r": 1}), [])
        self.assertEqual(self.compute({"r": 1}, {"r": None}), [])
        self.assertEqual(self.compute({"r": None}, {"r": None}), [])

    def test_the_same_state_or_a_new_row_is_no_flip(self):
        self.assertEqual(self.compute({"r": 1}, {"r": 1, "new": -1}), [])


class ValueTests(unittest.TestCase):
    def compute(self, before, after):
        return changes.compute({}, {}, [], [], before, after)

    def test_at_most_three_largest_absolute_changes_first(self):  # criterion 5
        before = [pos("A", 100), pos("B", 100), pos("C", 100), pos("D", 100), pos("E", 100)]
        after = [pos("A", 110), pos("B", 60), pos("C", 130), pos("D", 105), pos("E", 100)]
        items = self.compute(before, after)
        self.assertEqual([(i["name"], i["delta_eur"]) for i in items], [("B", -40.0), ("C", 30.0), ("A", 10.0)])
        self.assertTrue(all(i["kind"] == "value" for i in items))
        self.assertEqual(set(items[0]), {"kind", "key", "name", "delta_eur"})

    def test_unchanged_positions_give_none(self):
        self.assertEqual(self.compute([pos("A", 100)], [pos("A", 100)]), [])

    def test_an_unknown_value_on_either_side_gives_none_for_that_position(self):
        items = self.compute([pos("A", None), pos("B", 100)], [pos("A", 120), pos("B", 150)])
        self.assertEqual([i["name"] for i in items], ["B"])
        items = self.compute([pos("A", 100), pos("B", 100)], [pos("A", None), pos("B", 150)])
        self.assertEqual([i["name"] for i in items], ["B"])

    def test_a_snapshot_without_rows_because_its_total_is_unknown_gives_none(self):
        self.assertEqual(self.compute(None, [pos("A", 100)]), [])
        self.assertEqual(self.compute([pos("A", 100)], None), [])

    def test_matching_is_by_isin_then_by_name(self):
        # the name changed but the ISIN is the same: one position
        items = self.compute([pos("Old name", 100, isin="DE1")], [pos("New name", 130, isin="DE1")])
        self.assertEqual([(i["name"], i["delta_eur"]) for i in items], [("New name", 30.0)])
        # no ISIN: the same name matches, a different name does not
        items = self.compute([pos("Same", 100), pos("Other", 100)], [pos("same", 90), pos("Third", 500)])
        self.assertEqual([(i["name"], i["delta_eur"]) for i in items], [("same", -10.0)])
        # a different ISIN never matches by name
        self.assertEqual(self.compute([pos("X", 100, isin="DE1")], [pos("X", 150, isin="DE2")]), [])

    def test_a_position_missing_on_one_side_gives_none(self):
        self.assertEqual(self.compute([pos("A", 100)], [pos("B", 200)]), [])

    def test_cash_is_not_a_position(self):
        self.assertEqual(self.compute([pos("Konto", 100, cash=True)], [pos("Konto", 900, cash=True)]), [])


class OrderAndSizeTests(unittest.TestCase):
    def full(self):
        before = {k: call(a, 50, k) for k, a in {"Zed": "HOLD", "Amy": "HOLD", "Bob": "SELL", "Cy": "REVIEW",
                                                   "Di": "HOLD", "Ed": "HOLD"}.items()}
        after = {"Zed": call("SELL", 50, "Zed"), "Amy": call("SELL", 50, "Amy"), "Bob": call("HOLD", 50, "Bob"),
                 "Cy": call("REDUCE", 50, "Cy"), "Di": call("HOLD", 70, "Di"), "Ed": call("HOLD", 90, "Ed")}
        regime = ([{"key": "r", "label": "Row", "now": 1}], [{"key": "r", "label": "Row", "now": -1}])
        rows = ([pos("P", 100), pos("Q", 100)], [pos("P", 110), pos("Q", 40)])
        return changes.compute(before, after, regime[0], regime[1], rows[0], rows[1])

    def test_order_is_sell_new_sell_cleared_action_confidence_safety_value(self):  # criterion 8
        items = self.full()
        self.assertEqual([(i["kind"], i["name"]) for i in items],
                         [("sell_new", "Amy"), ("sell_new", "Zed"), ("sell_cleared", "Bob"), ("action", "Cy"),
                          ("confidence", "Di"), ("confidence", "Ed"), ("safety", "Row"), ("value", "Q"),
                          ("value", "P")])

    def test_limit_cuts_and_counts(self):
        items = self.full()
        shown, more = changes.limit(items, changes.BRIEF_ITEMS)
        self.assertEqual((len(shown), more), (3, 6))
        self.assertEqual(changes.limit(items[:2], 3), (items[:2], 0))
        self.assertEqual((changes.PAGE_ITEMS, changes.BRIEF_ITEMS), (8, 3))


class TextTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(i18n.set_lang, "en")

    def items(self):
        return [{"kind": "sell_new", "key": "A", "name": "Alpha", "from": "HOLD", "to": "SELL"},
                {"kind": "confidence", "key": "B", "name": "Beta", "confidence_from": 50, "confidence_to": 61},
                {"kind": "safety", "key": "r", "name": "Gesamtsystem", "from": 1, "to": -1},
                {"kind": "value", "key": "C", "name": "Gamma", "delta_eur": -1250.0}]

    def test_english_line_cuts_to_three_with_a_more_marker(self):
        i18n.set_lang("en")
        self.assertEqual(changes_text.brief_line(self.items()),
                         "Since the last brief: Alpha: HOLD → SELL; Beta: Confidence 50 → 61; "
                         "Gesamtsystem: Positive → Negative; + 1 more")

    def test_german_line_uses_german_words(self):
        i18n.set_lang("de")
        text = changes_text.brief_line(self.items())
        self.assertEqual(text, "Seit dem letzten Brief: Alpha: HALTEN → VERKAUFEN; Beta: Konfidenz 50 → 61; "
                               "Gesamtsystem: Positiv → Negativ; + 1 weitere")

    def test_no_items_no_line(self):
        self.assertEqual(changes_text.brief_line([]), "")

    def test_value_text_is_a_signed_whole_euro_amount(self):
        i18n.set_lang("en")
        self.assertEqual(changes_text.line(self.items()[3]), "Gamma: −1 250 €")
        i18n.set_lang("de")
        self.assertEqual(changes_text.line(self.items()[3]), "Gamma: −1.250 €")


if __name__ == "__main__":
    unittest.main()
