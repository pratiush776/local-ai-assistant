"""Shapers: code that makes a service's tools for the model from its server's results.

A definition names its shaper (`"shaper": "gmail"`); its entries are then the server's
calls the shaper may make (`CALLS`), never on the menu. A shaper module gives the
names of the tools it makes (`NAMES`), so the settings can check them before anything
connects, and makes them (`tools(server, hub)`), each calling through `Hub.fetch`.
"""

from assistant.mcp.shapers import gmail

SHAPERS = {"gmail": gmail}
