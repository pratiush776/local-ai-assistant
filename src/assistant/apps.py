"""Every app the island can hold, by name: its words for the model (`APPS`, its
`app_view.App`), and what it offers to read and change its items (`PROVIDERS`, its
`app_view.Provider`, in the order the page lists the apps: Mail, Reminders, Calendar,
Clock, Knowledge). An app with no provider here is not offered: its calls answer 404.
An app with no words would not be told to the model. A tab whose search reads that
tab's items alone is in `SEARCHED_TABS` (Knowledge's Spaces)."""

from assistant import (
    app_view,
    calendar_view,
    clock_view,
    knowledge_view,
    mail_view,
    reminders_view,
)

APPS: dict[str, app_view.App] = {
    app.name: app
    for app in (
        mail_view.APP,
        reminders_view.APP,
        calendar_view.APP,
        clock_view.APP,
        knowledge_view.APP,
    )
}
PROVIDERS: dict[str, app_view.Provider] = {
    "mail": mail_view.PROVIDER,
    "reminders": reminders_view.PROVIDER,
    "calendar": calendar_view.PROVIDER,
    "clock": clock_view.PROVIDER,
    "knowledge": knowledge_view.PROVIDER,
}
# The tabs, by app, whose search reads the tab's own items alone: a search made there
# names the tab with its words (`GET /v0/apps/{app}/items?tab=&q=`).
SEARCHED_TABS: dict[str, tuple[str, ...]] = {"knowledge": knowledge_view.SEARCHED_TABS}
