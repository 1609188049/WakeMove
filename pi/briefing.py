"""Morning rewards on the dashboard: the wake-up streak and the briefing that finishing unlocks."""
from datetime import datetime, timedelta
from uuid import uuid4

CALENDAR_DAYS = 12 * 7 + 7
MAX_TODOS, MAX_TEXT = 30, 120
UNITS = ("celsius", "fahrenheit")


def streaks(days, today):
    """Current and longest runs of consecutive days. Today still counts as pending, not as a break."""
    current = 0
    day = today if today in days else today - timedelta(days=1)
    while day in days:
        current += 1
        day -= timedelta(days=1)
    best = run = 0
    previous = None
    for day in sorted(days):
        run = run + 1 if previous is not None and day - previous == timedelta(days=1) else 1
        best = max(best, run)
        previous = day
    return current, best


def _number(value, low, high):
    if type(value) not in (int, float) or not low <= value <= high:
        raise ValueError
    return float(value)


class Briefing:
    """The streak calendar, to-dos and weather location, saved in the history database."""

    ACTIONS = {"todo_add", "todo_done", "todo_delete", "todo_clear", "location"}

    def __init__(self, history):
        self.history = history
        self.days = history.completed_days()
        self.todos = history.load("todos", [])
        self.location = history.load("location", None)

    def completed(self, now):
        self.days.add(datetime.fromtimestamp(now).date())

    def apply(self, action, request):
        """Change the to-dos or location. Return an error message, or None on success."""
        if action == "location":
            name = request["name"]
            if not isinstance(name, str) or not 0 < len(name.strip()) <= 80 or request["unit"] not in UNITS:
                raise ValueError
            self.location = {"name": name.strip(), "unit": request["unit"],
                             "latitude": _number(request["latitude"], -90, 90),
                             "longitude": _number(request["longitude"], -180, 180)}
            self.history.save("location", self.location)
            return None
        if action == "todo_add":
            text = request["text"].strip() if isinstance(request["text"], str) else ""
            if not 0 < len(text) <= MAX_TEXT:
                return f"Write a to-do of up to {MAX_TEXT} characters"
            if len(self.todos) >= MAX_TODOS:
                return "The list is full. Clear finished to-dos first"
            self.todos.append({"id": uuid4().hex[:10], "text": text, "done": False})
        elif action == "todo_clear":
            self.todos = [todo for todo in self.todos if not todo["done"]]
        else:
            todo = next((todo for todo in self.todos if todo["id"] == request["id"]), None)
            if todo is None:
                return "That to-do no longer exists"
            if action == "todo_delete":
                self.todos.remove(todo)
            elif type(request["done"]) is bool:
                todo["done"] = request["done"]
            else:
                raise ValueError
        self.history.save("todos", self.todos)
        return None

    def snapshot(self, now):
        today = datetime.fromtimestamp(now).date()
        current, best = streaks(self.days, today)
        start = today - timedelta(days=CALENDAR_DAYS)
        return {
            "today": today.isoformat(),
            "streak": current,
            "best_streak": best,
            "unlocked": today in self.days,
            "done_days": sorted(day.isoformat() for day in self.days if day >= start),
            "todos": self.todos,
            "location": self.location,
        }
