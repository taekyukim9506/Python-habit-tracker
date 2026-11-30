"""Verify that consecutive display numbers select stable database records."""

import unittest
from datetime import datetime

from habit_tracker.habit import Habit
from habit_tracker.main import run_cli
from habit_tracker.service import HabitService
from habit_tracker.storage import HabitRepository


class TestDisplayNumbers(unittest.TestCase):
    """Exercise deletions and selections where display numbers differ from IDs."""

    def setUp(self) -> None:
        self.repository = HabitRepository(":memory:")
        self.addCleanup(self.repository.close)
        self.service = HabitService(self.repository)
        self.habits = [
            self.repository.add_habit(Habit(
                name, "Complete the task", period,
                created_at=datetime(2024, 1, 1)
            ))
            for name, period in (("Read", "daily"), ("Walk", "daily"),
                                 ("Exercise", "weekly"), ("Study", "daily"))
        ]

    def session(self, *answers: str) -> str:
        responses = iter(answers)
        output = []
        run_cli(self.service, input_fn=lambda _: next(responses),
                output_fn=output.append,
                now_fn=lambda: datetime(2024, 1, 29, 12))
        self.assertEqual(list(responses), [])
        return "\n".join(output)

    def test_delete_middle_habit_renumbers_without_changing_ids(self) -> None:
        output = self.session("7", "2", "y", "2", "0")
        self.assertIn("[Habit 2] Exercise", output)
        self.assertIn("[Habit 3] Study", output)
        self.assertEqual([h.habit_id for h in self.service.list_habits()],
                         [1, 3, 4])

    def test_complete_and_delete_use_display_number_after_gap(self) -> None:
        self.repository.delete_habit(2)
        output = self.session("4", "2", "0")
        self.assertIn("Completion recorded: [2-1]", output)
        self.assertEqual(len(self.service.get_history(3)), 1)
        self.assertEqual(self.service.get_history(1), [])
        self.session("7", "2", "y", "0")
        self.assertEqual([h.habit_id for h in self.service.list_habits()], [1, 4])

    def test_undo_renumbers_history_and_selects_remaining_record(self) -> None:
        # Interleave another habit's record so completion IDs are not positions.
        self.repository.add_completion(1, datetime(2024, 1, 2))
        records = [self.repository.add_completion(3, datetime(2024, 1, day))
                   for day in (3, 4, 5, 6)]
        self.repository.delete_habit(2)
        self.session("6", "2", "3", "y", "0")
        output = self.session("5", "2", "0")
        self.assertIn("[2-3] 2024-01-06", output)
        self.assertNotIn("[2-4]", output)
        self.assertEqual(self.service.get_history(3),
                         [records[0], records[1], records[3]])
        self.session("6", "2", "3", "y", "0")
        self.assertEqual(self.service.get_history(3), records[:2])
        self.assertEqual(len(self.service.get_history(1)), 1)

    def test_new_habit_appears_last_after_deletion(self) -> None:
        output = self.session("7", "2", "y", "1", "Sleep",
                              "Sleep on time", "daily", "2", "0")
        self.assertIn("Habit created: [Habit 4] Sleep", output)
        self.assertEqual([h.name for h in self.service.list_habits()],
                         ["Read", "Exercise", "Study", "Sleep"])

    def test_filtered_and_analytics_views_keep_global_habit_numbers(self) -> None:
        self.repository.delete_habit(2)
        self.repository.add_completion(3, datetime(2024, 1, 8))
        for answers in (("3", "weekly"), ("8", "2"), ("9",),
                        ("10",), ("11",)):
            with self.subTest(answers=answers):
                output = self.session(*answers, "0")
                self.assertIn("[Habit 2] Exercise", output)
                self.assertNotIn("[Habit 3] Exercise", output)

    def test_invalid_completion_number_preserves_records(self) -> None:
        saved = self.repository.add_completion(3, datetime(2024, 1, 8))
        self.repository.delete_habit(2)
        for invalid in ("0", "-1", "abc", "2-1", "99"):
            with self.subTest(invalid=invalid):
                output = self.session("6", "2", invalid, "0")
                self.assertIn("Error:", output)
                self.assertEqual(self.service.get_history(3), [saved])

    def test_cancelled_undo_preserves_numbering(self) -> None:
        self.repository.add_completion(3, datetime(2024, 1, 8))
        self.repository.add_completion(3, datetime(2024, 1, 15))
        self.repository.delete_habit(2)
        output = self.session("6", "2", "1", "n", "5", "2", "0")
        self.assertIn("Cancelled.", output)
        self.assertIn("[2-2] 2024-01-15", output)
        self.assertEqual(len(self.service.get_history(3)), 2)


if __name__ == "__main__":
    unittest.main()
