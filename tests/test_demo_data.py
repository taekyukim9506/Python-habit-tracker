"""Verify the demonstration dataset and its expected analytics."""

import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from habit_tracker.analytics import (
    attention_summary,
    current_streak,
    habits_needing_attention,
    longest_streak,
)
from habit_tracker.demo_data import (
    DEMO_REFERENCE_TIME,
    create_demo_database,
)
from habit_tracker.habit import Habit
from habit_tracker.storage import HabitRepository


class TestDemoData(unittest.TestCase):
    """Check realistic fixture data through the actual SQLite repository."""

    def setUp(self) -> None:
        """Build a fresh demonstration database for each test."""
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)

        self.directory = Path(temporary_directory.name)
        self.demo_path = self.directory / "demo.db"

        create_demo_database(self.demo_path)

        self.repository = HabitRepository(self.demo_path)
        self.addCleanup(self.repository.close)

        self.habits = self.repository.list_habits()
        self.by_name = {habit.name: habit for habit in self.habits}

    def test_demo_has_five_expected_habits(self) -> None:
        """The dataset includes three daily and two weekly habits."""
        actual = {
            habit.name: habit.periodicity for habit in self.habits
        }

        self.assertEqual(
            actual,
            {
                "Study Python": "daily",
                "Read a book": "daily",
                "Walk for 20 minutes": "daily",
                "Exercise": "weekly",
                "Review weekly goals": "weekly",
            },
        )
        self.assertEqual(len(self.habits), 5)

    def test_reference_time_is_fixed(self) -> None:
        """Demo analytics use the Monday after the four completed weeks."""
        self.assertEqual(
            DEMO_REFERENCE_TIME, datetime(2024, 1, 29, 12)
        )

    def test_completion_counts_match_patterns(self) -> None:
        """Each habit has the intended number of check-offs."""
        expected_counts = {
            "Study Python": 28,
            "Read a book": 24,
            "Walk for 20 minutes": 14,
            "Exercise": 4,
            "Review weekly goals": 3,
        }

        for name, expected in expected_counts.items():
            with self.subTest(habit=name):
                history = self.repository.list_completions(
                    self.by_name[name].habit_id
                )

                self.assertEqual(len(history), expected)

    def test_records_stay_inside_four_week_window(self) -> None:
        """Every completion belongs to the fixture window and its habit."""
        window_start = datetime(2024, 1, 1)
        window_end = datetime(2024, 1, 29)

        for habit in self.habits:
            with self.subTest(habit=habit.name):
                self.assertLess(habit.created_at, window_start)

                for completion in self.repository.list_completions(
                    habit.habit_id
                ):
                    self.assertEqual(
                        completion.habit_id, habit.habit_id
                    )
                    self.assertGreaterEqual(
                        completion.completed_at, window_start
                    )
                    self.assertLess(
                        completion.completed_at, window_end
                    )

    def test_longest_streaks_match_expected_results(self) -> None:
        """Analytics reproduce the known daily and weekly streaks."""
        expected_streaks = {
            "Study Python": 28,
            "Read a book": 6,
            "Walk for 20 minutes": 1,
            "Exercise": 4,
            "Review weekly goals": 2,
        }

        for name, expected in expected_streaks.items():
            with self.subTest(habit=name):
                habit = self.by_name[name]
                records = self.repository.list_completions(
                    habit.habit_id
                )

                self.assertEqual(
                    longest_streak(
                        habit, records, DEMO_REFERENCE_TIME
                    ),
                    expected,
                )

    def test_current_streaks_match_reference_time(self) -> None:
        """A missed Sunday breaks daily streaks before the demo Monday."""
        expected_streaks = {
            "Study Python": 28,
            "Read a book": 0,
            "Walk for 20 minutes": 0,
            "Exercise": 4,
            "Review weekly goals": 2,
        }

        for name, expected in expected_streaks.items():
            with self.subTest(habit=name):
                habit = self.by_name[name]
                records = self.repository.list_completions(
                    habit.habit_id
                )

                self.assertEqual(
                    current_streak(
                        habit, records, DEMO_REFERENCE_TIME
                    ),
                    expected,
                )

    def test_completion_rates_match_fixture_patterns(self) -> None:
        """The four-week summaries use the correct daily or weekly totals."""
        expected = {
            "Study Python": (28, 28),
            "Read a book": (24, 28),
            "Walk for 20 minutes": (14, 28),
            "Exercise": (4, 4),
            "Review weekly goals": (3, 4),
        }

        for name, (completed, eligible) in expected.items():
            with self.subTest(habit=name):
                habit = self.by_name[name]
                records = self.repository.list_completions(
                    habit.habit_id
                )
                summary = attention_summary(
                    habit, records, DEMO_REFERENCE_TIME
                )

                self.assertEqual(summary.completed_periods, completed)
                self.assertEqual(summary.eligible_periods, eligible)
                self.assertEqual(
                    summary.missed_periods, eligible - completed
                )
                self.assertAlmostEqual(
                    summary.completion_rate,
                    completed / eligible * 100,
                )

    def test_attention_ranking_matches_expected_order(self) -> None:
        """Only the three imperfect histories appear in attention results."""
        records = [
            completion
            for habit in self.habits
            for completion in self.repository.list_completions(
                habit.habit_id
            )
        ]

        results = habits_needing_attention(
            self.habits, records, DEMO_REFERENCE_TIME
        )

        self.assertEqual(
            [summary.habit.name for summary in results],
            [
                "Walk for 20 minutes",
                "Review weekly goals",
                "Read a book",
            ],
        )

    def test_existing_demo_is_not_overwritten(self) -> None:
        """Repeating creation cannot duplicate or replace existing data."""
        before = self.demo_path.read_bytes()

        with self.assertRaises(FileExistsError):
            create_demo_database(self.demo_path)

        self.assertEqual(self.demo_path.read_bytes(), before)
        self.assertEqual(len(self.repository.list_habits()), 5)

    def test_existing_personal_database_is_protected(self) -> None:
        """An existing personal database cannot be used as a demo target."""
        personal_path = self.directory / "habits.db"
        personal_repository = HabitRepository(personal_path)
        self.addCleanup(personal_repository.close)

        saved = personal_repository.add_habit(
            Habit("Personal habit", "Keep my existing data", "daily")
        )
        before = personal_path.read_bytes()

        with self.assertRaises(FileExistsError):
            create_demo_database(personal_path)

        self.assertEqual(personal_path.read_bytes(), before)
        self.assertEqual(
            personal_repository.get_habit(saved.habit_id).name,
            "Personal habit",
        )
        self.assertEqual(len(personal_repository.list_habits()), 1)


if __name__ == "__main__":
    unittest.main()