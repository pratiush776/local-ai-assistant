"""People — the assistant's own curated knowledge of the humans and businesses in the
user's life: who they are, your names for them, the handles you have confirmed (the trust
list), who they are to each other, and dated, source-tagged notes.

All records are person-owned rows in the application database; the search indexes are
derived from them and rebuildable. This package owns the schema and (from Phase 1) the
data access; the tools that expose it live in `assistant.tools`.
"""
