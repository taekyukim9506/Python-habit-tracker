"""Test terminal workflows using simulated input and a temporary database."""

import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from habit_tracker.habit import Habit
from habit_tracker.main import run_cli
from habit_tracker.service import HabitService
from habit_tracker.storage import HabitRepository


class TestHabitCLI(unittest.TestCase):
    """Check menu behaviour and its effects on stored records."""

    def setUp(self) -> None:
        """Create a separate database for each simulated session."""
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)

        database_path = Path(temporary_directory.name) / "cli_test.db"
        self.repository = HabitRepository(database_path)
        self.addCleanup(self.repository.close)
        self.service = HabitService(self.repository)

    def run_session(
        self,
        *answers: str,
        as_of: datetime | None = None,
    ) -> str:
        """Run the menu with scripted answers and capture its output."""
        responses = iter(answers)
        output = []

        def simulated_input(prompt: str) -> str:
            output.append(prompt)

            try:
                return next(responses)
            except StopIteration:
                self.fail("The CLI requested more input than expected.")

        clock = datetime.now if as_of is None else lambda: as_of

        run_cli(
            self.service,
            input_fn=simulated_input,
            output_fn=output.append,
            now_fn=clock,
        )

        # Unused answers can indicate that the menu exited too early.
        self.assertEqual(list(responses), [])
        return "\n".join(output)

    def add_existing_habit(self, periodicity: str = "daily") -> Habit:
        """Save an older habit for reproducible analytics scenarios."""
        return self.repository.add_habit(
            Habit(
                name="Read" if periodicity == "daily" else "Exercise",
                description="Complete the planned task",
                periodicity=periodicity,
                created_at=datetime(2023, 12, 1),
            )
        )

    def test_exit_without_changes(self) -> None:
        """Exiting immediately leaves the database empty."""
        output = self.run_session("0")

        self.assertIn("Goodbye", output)
        self.assertEqual(self.service.list_habits(), [])

    def test_create_and_list_habit(self) -> None:
        """A habit created through the menu appears in the saved list."""
        output = self.run_session(
            "1", "Read", "Read ten pages", "daily",
            "2",
            "0",
        )

        habits = self.service.list_habits()

        self.assertEqual(len(habits), 1)
        self.assertEqual(habits[0].name, "Read")
        self.assertEqual(habits[0].description, "Read ten pages")
        self.assertEqual(habits[0].periodicity, "daily")
        self.assertIn("Habit created", output)
        self.assertIn("Read ten pages", output)

    def test_invalid_menu_choice_returns_to_menu(self) -> None:
        """An unknown option shows an explanation and allows another choice."""
        output = self.run_session("99", "0")

        self.assertIn("Invalid menu option", output)
        self.assertIn("Goodbye", output)

    def test_invalid_habit_is_not_saved(self) -> None:
        """A rejected schedule returns to the menu without creating data."""
        output = self.run_session(
            "1", "Read", "Read ten pages", "monthly",
            "0",
        )

        self.assertIn("Periodicity must be", output)
        self.assertEqual(self.service.list_habits(), [])

    def test_empty_habit_list_has_clear_message(self) -> None:
        """An empty list is explained instead of displaying a blank result."""
        output = self.run_session("2", "0")

        self.assertIn("No habits found", output)

    def test_filter_displays_only_matching_habits(self) -> None:
        """The weekly filter excludes daily habits."""
        self.add_existing_habit("daily")
        self.add_existing_habit("weekly")

        output = self.run_session("3", "weekly", "0")

        self.assertIn("Exercise", output)
        self.assertNotIn("Read", output)

    def test_complete_and_view_history(self) -> None:
        """A check-off made through the menu appears in its history."""
        habit = self.add_existing_habit()
        habit_id = str(habit.habit_id)

        output = self.run_session(
            "4", habit_id,
            "5", habit_id,
            "0",
        )

        history = self.service.get_history(habit.habit_id)

        self.assertEqual(len(history), 1)
        self.assertIn("Completion recorded", output)
        self.assertIn(
            history[0].completed_at.strftime("%Y-%m-%d"), output
        )

    def test_invalid_id_text_does_not_create_completion(self) -> None:
        """Non-numeric identifiers produce a readable message."""
        habit = self.add_existing_habit()

        output = self.run_session("4", "abc", "0")

        self.assertIn("Number must be a positive integer", output)
        self.assertEqual(self.service.get_history(habit.habit_id), [])

    def test_missing_habit_does_not_stop_menu(self) -> None:
        """A missing ID reports the problem and permits a normal exit."""
        output = self.run_session("4", "999", "0")

        self.assertIn("was not found", output)
        self.assertIn("Goodbye", output)

    def test_cancelled_deletion_preserves_habit(self) -> None:
        """Answering no keeps the habit and its completion history."""
        habit = self.add_existing_habit()
        completion = self.service.complete_habit(habit.habit_id)

        output = self.run_session(
            "7", str(habit.habit_id), "n",
            "0",
        )

        self.assertIn("Cancelled", output)
        self.assertEqual(
            self.service.get_history(habit.habit_id), [completion]
        )

    def test_confirmed_deletion_removes_habit(self) -> None:
        """Explicit confirmation removes the selected habit."""
        habit = self.add_existing_habit()

        output = self.run_session(
            "7", str(habit.habit_id), "y",
            "0",
        )

        self.assertIn("Habit deleted", output)
        self.assertEqual(self.service.list_habits(), [])

    def test_confirmed_undo_removes_selected_completion(self) -> None:
        """The menu passes both identifiers to the undo operation."""
        habit = self.add_existing_habit()
        completion = self.service.complete_habit(habit.habit_id)

        output = self.run_session(
            "6",
            str(habit.habit_id),
            str(completion.completion_id),
            "y",
            "0",
        )

        self.assertIn("Completion removed", output)
        self.assertEqual(self.service.get_history(habit.habit_id), [])

    def test_statistics_show_streaks_and_insufficient_data(self) -> None:
        """A new habit displays zero streaks and explains its short history."""
        habit = self.service.create_habit(
            "Read", "Read ten pages", "daily"
        )

        output = self.run_session("8", str(habit.habit_id), "0")

        self.assertIn("Current streak: 0 days", output)
        self.assertIn("Longest streak: 0 days", output)
        self.assertIn("Insufficient data", output)

    def test_longest_streak_results_show_units(self) -> None:
        """A weekly result is labelled in weeks."""
        habit = self.add_existing_habit("weekly")
        self.repository.add_completion(
            habit.habit_id, datetime(2024, 1, 8, 10)
        )
        self.repository.add_completion(
            habit.habit_id, datetime(2024, 1, 15, 10)
        )

        output = self.run_session(
            "9", "0", as_of=datetime(2024, 1, 29, 12)
        )

        self.assertIn("Exercise", output)
        self.assertIn("2 weeks", output)

    def test_due_habits_excludes_completed_current_period(self) -> None:
        """The due view omits a habit already completed today."""
        daily = self.add_existing_habit("daily")
        self.add_existing_habit("weekly")
        self.repository.add_completion(
            daily.habit_id, datetime(2024, 1, 29, 10)
        )

        output = self.run_session(
            "10", "0", as_of=datetime(2024, 1, 29, 12)
        )

        self.assertIn("Exercise", output)
        self.assertNotIn("Read", output)

    def test_attention_view_displays_rate_and_missed_periods(self) -> None:
        """The attention view explains a habit's completion performance."""
        habit = self.add_existing_habit("weekly")
        self.repository.add_completion(
            habit.habit_id, datetime(2024, 1, 8, 10)
        )

        output = self.run_session(
            "11", "0", as_of=datetime(2024, 1, 29, 12)
        )

        self.assertIn("Exercise", output)
        self.assertIn("25.0%", output)
        self.assertIn("Missed: 3", output)


if __name__ == "__main__":
    unittest.main()