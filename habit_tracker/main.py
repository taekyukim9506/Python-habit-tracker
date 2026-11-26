"""Provide the terminal interface for the habit tracker."""

import sqlite3
import argparse
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from habit_tracker import analytics
from habit_tracker.habit import Habit
from habit_tracker.service import HabitService
from habit_tracker.storage import HabitRepository
from habit_tracker.demo_data import (
    DEMO_REFERENCE_TIME,
    create_demo_database,
    validate_demo_database,
)


MENU = """
Habit Tracker

1. Create habit
2. List all habits
3. Filter habits by periodicity
4. Complete habit
5. View completion history
6. Undo completion
7. Delete habit
8. View habit statistics
9. View longest streaks across habits
10. View due habits
11. View habits needing attention
0. Exit
"""


def run_cli(
    service: HabitService,
    *,
    input_fn: Callable[[str], str] = input,
    output_fn: Callable[[str], None] = print,
    now_fn: Callable[[], datetime] = datetime.now,
    read_only: bool = False,
) -> None:
    """Run the menu until the user exits.

    Input, output, and the analytics clock can be supplied by tests.
    Read-only sessions allow inspection but block changes to data.
    The caller remains responsible for closing the repository.
    """

    def read_id(prompt: str) -> int:
        """Convert terminal input into a positive database identifier."""
        try:
            identifier = int(input_fn(prompt).strip())
        except ValueError:
            raise ValueError("ID must be a positive integer.") from None

        if identifier <= 0:
            raise ValueError("ID must be a positive integer.")

        return identifier

    def confirm(prompt: str) -> bool:
        """Accept explicit yes or no, with Enter cancelling the action."""
        while True:
            answer = input_fn(prompt).strip().lower()

            if answer in ("y", "yes"):
                return True

            if answer in ("", "n", "no"):
                return False

            output_fn("Please enter y or n.")

    def show_habits(habits: list[Habit]) -> None:
        """Display habit identifiers, schedules, and task descriptions."""
        if not habits:
            output_fn("No habits found.")
            return

        for habit in habits:
            output_fn(
                f"[{habit.habit_id}] {habit.name} ({habit.periodicity})"
                f"\n  {habit.description}"
            )

    def period_unit(habit: Habit, count: int) -> str:
        """Return the unit used to display a habit's streak counts."""
        unit = "day" if habit.periodicity == "daily" else "week"
        return unit if count == 1 else unit + "s"

    def load_analytics_data():
        """Collect habits and their histories for a combined analysis."""
        habits = service.list_habits()
        records = [
            completion
            for habit in habits
            for completion in service.get_history(habit.habit_id)
        ]
        return habits, records

    def create_habit() -> None:
        """Collect habit details and save a validated habit."""
        name = input_fn("Habit name: ")
        description = input_fn("Task description: ")
        periodicity = input_fn("Periodicity (daily/weekly): ")

        habit = service.create_habit(name, description, periodicity)
        output_fn(f"Habit created: [{habit.habit_id}] {habit.name}")

    def filter_habits() -> None:
        """Display habits matching the requested schedule."""
        periodicity = input_fn("Periodicity (daily/weekly): ")
        habits = analytics.filter_by_periodicity(
            service.list_habits(), periodicity
        )
        show_habits(habits)

    def complete_habit() -> None:
        """Record a check-off using the actual current local time."""
        habit_id = read_id("Habit ID: ")
        completion = service.complete_habit(habit_id)

        output_fn(
            f"Completion recorded: [{completion.completion_id}] "
            f"{completion.completed_at:%Y-%m-%d %H:%M:%S}"
        )

    def show_history() -> None:
        """Display the selected habit's check-offs chronologically."""
        habit_id = read_id("Habit ID: ")
        habit = service.get_habit(habit_id)
        history = service.get_history(habit_id)

        output_fn(f"Completion history: {habit.name}")

        if not history:
            output_fn("No completions recorded.")
            return

        for completion in history:
            output_fn(
                f"[{completion.completion_id}] "
                f"{completion.completed_at:%Y-%m-%d %H:%M:%S}"
            )

    def undo_completion() -> None:
        """Confirm the exact check-off before removing it."""
        habit_id = read_id("Habit ID: ")
        habit = service.get_habit(habit_id)
        history = service.get_history(habit_id)

        if not history:
            output_fn("No completions recorded.")
            return

        for completion in history:
            output_fn(
                f"[{completion.completion_id}] "
                f"{completion.completed_at:%Y-%m-%d %H:%M:%S}"
            )

        completion_id = read_id("Completion ID: ")
        selected = next(
            (
                completion
                for completion in history
                if completion.completion_id == completion_id
            ),
            None,
        )

        if selected is None:
            raise LookupError(
                f"Completion {completion_id} was not found "
                f"for habit {habit_id}."
            )

        confirmed = confirm(
            f"Remove check-off from {selected.completed_at:%Y-%m-%d %H:%M:%S}"
            f" for '{habit.name}'? [y/N]: "
        )
        removed = service.undo_completion(
            habit_id, completion_id, confirmed=confirmed
        )

        output_fn("Completion removed." if removed else "Cancelled.")

    def delete_habit() -> None:
        """Explain the deletion and ask for confirmation."""
        habit_id = read_id("Habit ID: ")
        habit = service.get_habit(habit_id)

        confirmed = confirm(
            f"Delete '{habit.name}' and all its completions? [y/N]: "
        )
        deleted = service.delete_habit(
            habit_id, confirmed=confirmed
        )

        output_fn("Habit deleted." if deleted else "Cancelled.")

    def show_statistics() -> None:
        """Display streaks and the four-week completion summary."""
        habit_id = read_id("Habit ID: ")
        habit = service.get_habit(habit_id)
        records = service.get_history(habit_id)
        as_of = now_fn()

        current = analytics.current_streak(habit, records, as_of)
        longest = analytics.longest_streak(habit, records, as_of)
        summary = analytics.attention_summary(habit, records, as_of)

        output_fn(f"Statistics: {habit.name}")
        output_fn(f"Current streak: {current} {period_unit(habit, current)}")
        output_fn(f"Longest streak: {longest} {period_unit(habit, longest)}")
        output_fn("Previous four completed calendar weeks:")

        if summary.completion_rate is None:
            output_fn("Insufficient data.")
            return

        output_fn(
            f"Completed: {summary.completed_periods}"
            f"/{summary.eligible_periods} periods"
        )
        output_fn(f"Missed: {summary.missed_periods}")
        output_fn(f"Completion rate: {summary.completion_rate:.1f}%")

    def show_longest_streaks() -> None:
        """Display all habits tied for the highest streak count."""
        habits, records = load_analytics_data()
        winners = analytics.longest_streaks(
            habits, records, now_fn()
        )

        if not winners:
            output_fn("No habits found.")
            return

        output_fn("Longest streaks by number of completed periods:")

        for habit, length in winners:
            output_fn(
                f"[{habit.habit_id}] {habit.name}: "
                f"{length} {period_unit(habit, length)}"
            )

    def show_due_habits() -> None:
        """Display habits still awaiting completion in the current period."""
        habits, records = load_analytics_data()
        due = analytics.due_habits(habits, records, now_fn())

        if not due:
            output_fn("No habits are currently due.")
            return

        show_habits(due)

    def show_attention() -> None:
        """Display ranked habits with missed eligible periods."""
        habits, records = load_analytics_data()
        results = analytics.habits_needing_attention(
            habits, records, now_fn()
        )

        output_fn("Previous four completed calendar weeks:")
        output_fn(
            "Habits with insufficient data are excluded; "
            "check individual statistics for details."
        )

        if not results:
            output_fn("No habits with missed eligible periods.")
            return

        for summary in results:
            output_fn(
                f"[{summary.habit.habit_id}] {summary.habit.name}"
                f" ({summary.habit.periodicity})"
                f" | {summary.completion_rate:.1f}%"
                f" | Missed: {summary.missed_periods}"
                f" | Eligible: {summary.eligible_periods}"
            )

    actions = {
        "1": create_habit,
        "2": lambda: show_habits(service.list_habits()),
        "3": filter_habits,
        "4": complete_habit,
        "5": show_history,
        "6": undo_completion,
        "7": delete_habit,
        "8": show_statistics,
        "9": show_longest_streaks,
        "10": show_due_habits,
        "11": show_attention,
    }

    try:
        while True:
            output_fn(MENU)
            choice = input_fn("Choose an option: ").strip()

            if choice == "0":
                output_fn("Goodbye.")
                return

            action = actions.get(choice)

            if action is None:
                output_fn("Invalid menu option. Please choose 0–11.")
                continue

            if read_only and choice in {"1", "4", "6", "7"}:
                output_fn(
                    "Demo mode is read-only. Start without --demo "
                    "to manage your own habits."
                )
                continue

            try:
                action()
            except (ValueError, LookupError) as error:
                output_fn(f"Error: {error}")
            except sqlite3.Error:
                output_fn(
                    "A database error occurred. The action could not "
                    "be completed. Please try again."
                )
    except (EOFError, KeyboardInterrupt):
        output_fn("\nGoodbye.")


def main() -> None:
    """Launch either the personal tracker or the fixed-date demonstration."""
    parser = argparse.ArgumentParser(
        description="Track daily and weekly habits."
    )
    parser.add_argument(
        "--demo",
        action="store_true",
        help="Open the read-only demonstration with a fixed analytics date.",
    )
    arguments = parser.parse_args()

    project_root = Path(__file__).resolve().parent.parent
    data_directory = project_root / "data"
    database_name = "demo.db" if arguments.demo else "habits.db"
    database_path = data_directory / database_name

    try:
        data_directory.mkdir(parents=True, exist_ok=True)

        if arguments.demo:
            try:
                create_demo_database(database_path)
            except FileExistsError:
                # Reuse the existing demo without inserting the records again.
                validate_demo_database(database_path)

        repository = HabitRepository(database_path)

    except (OSError, sqlite3.Error, ValueError) as error:
        print(f"Could not open the habit database: {error}")
        return

    try:
        service = HabitService(repository)

        if arguments.demo:
            print("\nDEMONSTRATION — READ-ONLY")
            print("Completion data: 1–28 January 2024")
            print(
                f"Analytics reference time: "
                f"{DEMO_REFERENCE_TIME:%Y-%m-%d %H:%M}"
            )
            print("Options 1, 4, 6, and 7 are unavailable in this mode.")

            run_cli(
                service,
                now_fn=lambda: DEMO_REFERENCE_TIME,
                read_only=True,
            )
        else:
            run_cli(service)

    finally:
        repository.close()

if __name__ == "__main__":
    main()