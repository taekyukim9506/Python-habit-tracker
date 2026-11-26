"""Check invalid input, database rules, and recovery from failed actions."""

import sqlite3
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from habit_tracker.demo_data import create_demo_database, validate_demo_database
from habit_tracker.habit import Habit
from habit_tracker.main import main, run_cli
from habit_tracker.service import HabitService
from habit_tracker.storage import HabitRepository, MAX_SQLITE_ID


class TestReliability(unittest.TestCase):
    """Use temporary files so failure tests cannot affect personal data."""

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.repository = HabitRepository(self.root / "test.db")
        self.addCleanup(self.repository.close)
        self.service = HabitService(self.repository)
        self.habit = self.repository.add_habit(
            Habit("Read", "Read ten pages", "daily",
                  created_at=datetime(2024, 1, 1))
        )

    def session(self, *answers: str) -> str:
        """Capture a complete menu session, including its normal exit."""
        responses = iter(answers)
        output = []
        run_cli(self.service, input_fn=lambda _: next(responses),
                output_fn=output.append,
                now_fn=lambda: datetime(2024, 1, 2, 12))
        self.assertEqual(list(responses), [])
        return "\n".join(output)

    def test_oversized_habit_id_returns_to_menu(self) -> None:
        """An integer beyond SQLite's range must not crash the menu."""
        output = self.session("8", str(MAX_SQLITE_ID + 1), "0")
        self.assertIn("exceeds the supported database range", output)
        self.assertIn("Goodbye", output)
        self.assertEqual(len(self.repository.list_habits()), 1)

    def test_oversized_completion_id_preserves_history(self) -> None:
        """Repository callers receive a validation error before SQL runs."""
        saved = self.repository.add_completion(
            self.habit.habit_id, datetime(2024, 1, 2, 10)
        )
        with self.assertRaises(ValueError):
            self.repository.delete_completion(self.habit.habit_id,
                                              MAX_SQLITE_ID + 1)
        self.assertEqual(self.repository.list_completions(
            self.habit.habit_id), [saved])

    def test_largest_supported_id_is_not_rejected_as_overflow(self) -> None:
        """The upper boundary is valid even when that record is absent."""
        with self.assertRaises(LookupError):
            self.repository.get_habit(MAX_SQLITE_ID)

    def test_singular_streak_labels(self) -> None:
        """A single daily or weekly completion uses the singular unit."""
        weekly = self.repository.add_habit(
            Habit("Exercise", "One workout", "weekly",
                  created_at=datetime(2024, 1, 1))
        )
        for habit, unit in ((self.habit, "day"), (weekly, "week")):
            with self.subTest(unit=unit):
                self.repository.add_completion(habit.habit_id,
                                               datetime(2024, 1, 2, 10))
                lines = self.session("8", str(habit.habit_id), "0").splitlines()
                self.assertIn(f"Current streak: 1 {unit}", lines)
                self.assertIn(f"Longest streak: 1 {unit}", lines)

    def test_database_rejects_invalid_periodicity(self) -> None:
        """The database protects its schedule rule even outside the model."""
        connection = self.repository._connection
        with self.assertRaises(sqlite3.IntegrityError):
            with connection:
                connection.execute(
                    "INSERT INTO habits (name, description, periodicity, "
                    "created_at) VALUES (?, ?, ?, ?)",
                    ("Invalid", "Invalid schedule", "monthly", "2024-01-01"),
                )
        self.assertEqual(len(self.repository.list_habits()), 1)

    def test_database_rejects_orphan_completion(self) -> None:
        """Foreign keys must be active on the repository's connection."""
        connection = self.repository._connection
        with self.assertRaises(sqlite3.IntegrityError):
            with connection:
                connection.execute(
                    "INSERT INTO completions (habit_id, completed_at) "
                    "VALUES (?, ?)", (999, "2024-01-02"),
                )
        self.assertEqual(connection.execute(
            "SELECT COUNT(*) FROM completions").fetchone()[0], 0)

    def test_failed_demo_creation_removes_partial_file(self) -> None:
        """A failed insert closes and removes the newly created demo."""
        path = self.root / "demo.db"
        with patch("habit_tracker.demo_data.HabitRepository.add_completion",
                   side_effect=sqlite3.OperationalError("Simulated failure")):
            with self.assertRaises(sqlite3.OperationalError):
                create_demo_database(path)
        self.assertFalse(path.exists())
        create_demo_database(path)
        validate_demo_database(path)

    def test_valid_demo_validation_preserves_bytes(self) -> None:
        """Inspecting a complete demo does not change its contents."""
        path = self.root / "demo.db"
        create_demo_database(path)
        before = path.read_bytes()
        validate_demo_database(path)
        self.assertEqual(path.read_bytes(), before)

    def test_invalid_demos_are_preserved(self) -> None:
        """Empty, corrupt, and incomplete demos require an explicit reset."""
        for kind in ("empty", "corrupt", "incomplete"):
            with self.subTest(kind=kind):
                path = self.root / f"{kind}.db"
                if kind == "incomplete":
                    create_demo_database(path)
                    connection = sqlite3.connect(path)
                    try:
                        with connection:
                            connection.execute("DELETE FROM completions")
                    finally:
                        connection.close()
                else:
                    path.write_bytes(b"" if kind == "empty" else b"not sqlite")
                before = path.read_bytes()
                with self.assertRaisesRegex(ValueError, "rename data/demo.db"):
                    validate_demo_database(path)
                self.assertEqual(path.read_bytes(), before)

    def test_invalid_demo_launch_does_not_open_menu(self) -> None:
        """Startup explains recovery without opening a misleading demo."""
        data = self.root / "data"
        data.mkdir()
        path = data / "demo.db"
        path.touch()
        with (
            patch("habit_tracker.main.__file__",
                  str(self.root / "habit_tracker" / "main.py")),
            patch("sys.argv", ["habit-tracker", "--demo"]),
            patch("habit_tracker.main.run_cli") as menu,
            patch("builtins.print") as output,
        ):
            main()
        menu.assert_not_called()
        self.assertIn("rename data/demo.db", output.call_args.args[0])
        self.assertEqual(path.read_bytes(), b"")

    def test_database_error_returns_to_menu(self) -> None:
        """A failed database action still permits a normal exit."""
        with patch.object(self.service, "list_habits",
                          side_effect=sqlite3.OperationalError("Locked")):
            output = self.session("2", "0")
        self.assertIn("A database error occurred", output)
        self.assertIn("Goodbye", output)

    def test_interrupted_input_exits_cleanly(self) -> None:
        """Ctrl+C and end-of-input end the session without a traceback."""
        for error in (KeyboardInterrupt, EOFError):
            with self.subTest(error=error.__name__):
                output = []
                with patch("builtins.input", side_effect=error) as reader:
                    run_cli(self.service, input_fn=reader,
                            output_fn=output.append)
                self.assertIn("Goodbye", "\n".join(output))


if __name__ == "__main__":
    unittest.main()
