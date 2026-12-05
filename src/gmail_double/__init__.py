"""A double of Google's Gmail tool server, answering from a mailbox file.

It lists Google's own `search_threads`, `get_thread`, `list_labels`, `label_thread`,
`unlabel_thread` and `create_label`, pinned from the live server's tool list
(`contract.json`), and speaks the protocol over standard input and output, so
the assistant talks to it through its door exactly as it will talk to Google's server.
It imports nothing from the assistant.
"""
