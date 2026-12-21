from unittest import TestCase

from newsclipper.morning_review import _final_check


class FinalEditorialCheckTests(TestCase):
    def test_renumbered_and_restored_cards_report_original_ids_once(self):
        cards = [{"id": i, "event_id": f"story-{i}"} for i in range(1, 5)]
        original = {"cards": cards[:3], "held": cards[3:]}
        final = {
            "cards": [dict(row, id=i) for i, row in enumerate(cards[1:], 1)],
            "options": [{"reason": "duplicate", "id": 1, "keep": 3},
                        {"reason": "duplicate", "id": 3, "keep": 1}],
        }
        audit = {"flags": [{"id": 1, "reason": "duplicate"}, {"id": 2, "reason": "duplicate"},
                           {"id": 3, "reason": "amount"}]}
        self.assertEqual(_final_check(original, final, audit),
                         {"cards": 3, "duplicate_pairs": [[2, 4]], "duplicate_flags": [2]})
