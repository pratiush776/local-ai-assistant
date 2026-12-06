"""Every app that can be open on a chat's screen (`assistant.app_view`), by name and by
the tools it shows its list and opens a row with, and what a view's note keeps
(`kept`). An app is one module with its `App` and its `View`, named here once.

The request builder imports nothing of the package, so the apps are handed to it here,
when this module is imported: `APPS` is the builder's (`context.builder.APPS`). The turn
loop, which builds every request, imports it (as the web calls do)."""

from assistant import app_view, calendar_view, clock_view, mail_view, reminders_view
from assistant.context import builder

VIEWS: tuple[type[app_view.View], ...] = (
    mail_view.View,
    reminders_view.View,
    calendar_view.View,
    clock_view.View,
)
APPS = builder.APPS
APPS.update({view.app.name: view.app for view in VIEWS})
DEFAULT = mail_view.APP.name  # the app the user's "start" opens when it names none

# The tools that make a list for the user, each app's. A list tool that shows its list
# only when no other one is in the turn reads these (`Screen.lists`).
LISTS = frozenset(app.list_tool for app in APPS.values())
TABS = frozenset(tab for app in APPS.values() for tab in app.tabs)
ROW_ACTIONS = frozenset(action for app in APPS.values() for action in app.row_actions)


def named(name: str | None) -> app_view.App | None:
    return APPS.get(name) if name is not None else None


def kept(data: dict) -> app_view.View | None:
    """The view an ``app_view`` note keeps (`data`); None for one that closed its
    app."""
    if data.get("closed"):
        return None
    view = next(view for view in VIEWS if view.app.name == data["app"])
    return view.of(data)
