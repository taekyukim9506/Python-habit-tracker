"""Test demo protection and application launch settings."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from habit_tracker.demo_data import (
    DEMO_REFERENCE_TIME,
    create_demo_database,
)
from habit_tracker.main import main, run_cli
from habit_tracker.service import HabitService
from habit_tracker.storage import HabitRepository


class TestDemoProtection(unittest.TestCase):
    """Check that demo menu actions cannot change the stored fixtures."""

    def setUp(self) -> None:
        """Create an isolated demo database for each test."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)

        self.database_path = Path(directory.name) / "demo.db"
        create_demo_database(self.database_path)

        self.repository = HabitRepository(self.database_path)
        self.addCleanup(self.repository.close)
        self.service = HabitService(self.repository)

    def test_demo_blocks_all_mutating_options(self) -> None:
        """Create, complete, undo, and delete are blocked before prompting."""
        answers = iter(["1", "4", "6", "7", "0"])
        output = []
        before = self.database_path.read_bytes()

        def simulated_input(prompt: str) -> str:
            self.assertEqual(prompt, "Choose an option: ")

            try:
                return next(answers)
            except StopIteration:
                self.fail("The demo requested unexpected input.")

        run_cli(
            self.service,
            input_fn=simulated_input,
            output_fn=output.append,
            now_fn=lambda: DEMO_REFERENCE_TIME,
            read_only=True,
        )

        self.assertEqual(list(answers), [])
        self.assertEqual(
            sum("Demo mode is read-only" in line for line in output),
            4,
        )
        self.assertEqual(self.database_path.read_bytes(), before)

    def test_demo_statistics_use_fixed_reference_time(self) -> None:
        """The demo shows its known active streak regardless of today's date."""
        habit = next(
            habit
            for habit in self.service.list_habits()
            if habit.name == "Study Python"
        )
        answers = iter(["8", str(habit.habit_id), "0"])
        output = []

        def simulated_input(prompt: str) -> str:
            try:
                return next(answers)
            except StopIteration:
                self.fail("The demo requested unexpected input.")

        run_cli(
            self.service,
            input_fn=simulated_input,
            output_fn=output.append,
            now_fn=lambda: DEMO_REFERENCE_TIME,
            read_only=True,
        )

        text = "\n".join(output)
        self.assertEqual(list(answers), [])
        self.assertIn("Current streak: 28 days", text)
        self.assertIn("Longest streak: 28 days", text)
        self.assertIn("Completion rate: 100.0%", text)


class TestApplicationLaunch(unittest.TestCase):
    """Check mode selection without accessing the user's actual databases."""

    def setUp(self) -> None:
        """Redirect the application's data directory to a temporary folder."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()

        fake_main_path = self.root / "habit_tracker" / "main.py"
        file_patch = patch(
            "habit_tracker.main.__file__", str(fake_main_path)
        )
        file_patch.start()
        self.addCleanup(file_patch.stop)

    def test_personal_launch_uses_personal_database(self) -> None:
        """Normal launch enables personal actions and does not create a demo."""
        repository = Mock(spec=HabitRepository)

        with (
            patch("sys.argv", ["habit-tracker"]),
            patch(
                "habit_tracker.main.HabitRepository",
                return_value=repository,
            ) as repository_class,
            patch("habit_tracker.main.create_demo_database") as create_demo,
            patch("habit_tracker.main.run_cli") as menu,
        ):
            main()

        repository_class.assert_called_once_with(
            self.root / "data" / "habits.db"
        )
        create_demo.assert_not_called()
        menu.assert_called_once()
        self.assertEqual(menu.call_args.kwargs, {})
        repository.close.assert_called_once()

    def test_demo_launch_sets_database_clock_and_read_only(self) -> None:
        """The demo flag selects its database and fixed analytics clock."""
        repository = Mock(spec=HabitRepository)
        demo_path = self.root / "data" / "demo.db"

        with (
            patch("sys.argv", ["habit-tracker", "--demo"]),
            patch(
                "habit_tracker.main.HabitRepository",
                return_value=repository,
            ) as repository_class,
            patch("habit_tracker.main.create_demo_database") as create_demo,
            patch("habit_tracker.main.run_cli") as menu,
            patch("builtins.print"),
        ):
            main()

        create_demo.assert_called_once_with(demo_path)
        repository_class.assert_called_once_with(demo_path)
        menu.assert_called_once()
        self.assertTrue(menu.call_args.kwargs["read_only"])
        self.assertEqual(
            menu.call_args.kwargs["now_fn"](), DEMO_REFERENCE_TIME
        )
        repository.close.assert_called_once()

    def test_existing_demo_can_be_opened_again(self) -> None:
        """An existing demo file does not prevent the menu from launching."""
        repository = Mock(spec=HabitRepository)
        data_directory = self.root / "data"
        data_directory.mkdir()
        create_demo_database(data_directory / "demo.db")

        with (
            patch("sys.argv", ["habit-tracker", "--demo"]),
            patch(
                "habit_tracker.main.create_demo_database",
                side_effect=FileExistsError,
            ),
            patch(
                "habit_tracker.main.HabitRepository",
                return_value=repository,
            ),
            patch("habit_tracker.main.run_cli") as menu,
            patch("builtins.print"),
        ):
            main()

        menu.assert_called_once()
        self.assertTrue(menu.call_args.kwargs["read_only"])
        repository.close.assert_called_once()

    def test_connection_closes_if_menu_fails(self) -> None:
        """An unexpected menu failure still releases the database."""
        repository = Mock(spec=HabitRepository)

        with (
            patch("sys.argv", ["habit-tracker"]),
            patch(
                "habit_tracker.main.HabitRepository",
                return_value=repository,
            ),
            patch(
                "habit_tracker.main.run_cli",
                side_effect=RuntimeError("Simulated menu failure"),
            ),
        ):
            with self.assertRaises(RuntimeError):
                main()

        repository.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()