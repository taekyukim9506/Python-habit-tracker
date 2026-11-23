"""Create reproducible demonstration data in a separate database."""

from datetime import datetime, timedelta
from pathlib import Path

from habit_tracker.habit import Habit
from habit_tracker.storage import HabitRepository


DEMO_START = datetime(2024, 1, 1)
DEMO_REFERENCE_TIME = datetime(2024, 1, 29, 12)
DEMO_CREATED_AT = datetime(2023, 12, 31, 9)


def create_demo_database(database_path: str | Path) -> None:
    """Create five habits with four weeks of completion records.

    The parent directory must exist. Existing files are never
    overwritten. If setup fails, the newly created database is removed.
    """
    database_path = Path(database_path)

    # Exclusive creation protects existing files, including personal data.
    with database_path.open("xb"):
        pass

    repository = None

    try:
        repository = HabitRepository(database_path)

        definitions = (
            (
                "Study Python",
                "Practise Python for 30 minutes",
                "daily",
                tuple(range(28)),
            ),
            (
                "Read a book",
                "Read ten pages",
                "daily",
                tuple(day for day in range(28) if day % 7 != 6),
            ),
            (
                "Walk for 20 minutes",
                "Take a walk outside for 20 minutes",
                "daily",
                tuple(range(0, 28, 2)),
            ),
            (
                "Exercise",
                "Complete one workout during the week",
                "weekly",
                (0, 7, 14, 21),
            ),
            (
                "Review weekly goals",
                "Review progress and plan the following week",
                "weekly",
                (0, 14, 21),
            ),
        )

        for name, description, periodicity, day_offsets in definitions:
            habit = repository.add_habit(
                Habit(
                    name=name,
                    description=description,
                    periodicity=periodicity,
                    created_at=DEMO_CREATED_AT,
                )
            )

            for day_offset in day_offsets:
                completed_at = DEMO_START + timedelta(
                    days=day_offset, hours=18
                )
                repository.add_completion(
                    habit.habit_id, completed_at
                )

    except Exception:
        # Close before removing the file because Windows locks open databases.
        if repository is not None:
            repository.close()
            repository = None

        database_path.unlink(missing_ok=True)
        raise

    finally:
        if repository is not None:
            repository.close()