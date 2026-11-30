"""The test suite never touches the owner's data (tests/conftest.py).

The code's data paths default to files under ./data, which in the owner's checkout are
live: the application database with their conversations, the knowledge index, the
traces. These tests pin the guard itself, so it can not be removed without a failure.
"""

import sqlite3
from pathlib import Path

import pytest

from assistant import storage
from assistant.conversations import record, store
from assistant.retrieval import sqlite as retrieval_sqlite
from assistant.trace import recorder

LIVE = (Path.cwd() / "data").resolve()


def test_the_default_database_is_a_scratch_file_for_the_whole_session():
    assert LIVE not in storage.APP_DB_PATH.resolve().parents
    # a call that forgets `db_path` lands in the scratch file, not in ./data
    thread_id = store.create_thread()
    assert store.get_thread(thread_id, db_path=storage.APP_DB_PATH) is not None
    assert record.entries(thread_id) == []


def test_the_knowledge_index_and_the_traces_are_scratch_too():
    assert LIVE not in retrieval_sqlite.DB_PATH.resolve().parents
    assert LIVE not in recorder.TRACE_DIR.resolve().parents
    assert LIVE not in recorder.CHUNKS_FILE.resolve().parents


@pytest.mark.parametrize("name", ["assistant.db", "rag.db"])
@pytest.mark.parametrize("form", ["relative", "absolute", "read-only uri", "path"])
def test_opening_a_live_database_fails_loudly(name, form):
    target = {
        "relative": f"data/{name}",
        "absolute": str(LIVE / name),
        "read-only uri": f"file:data/{name}?mode=ro",
        "path": LIVE / name,
    }[form]
    with pytest.raises(RuntimeError, match="live database"):
        sqlite3.connect(target, uri=form == "read-only uri")


def test_a_scratch_or_in_memory_database_opens_as_usual(tmp_path):
    with sqlite3.connect(tmp_path / "scratch.db") as con:
        con.execute("CREATE TABLE t (x)")
    with sqlite3.connect(":memory:") as con:
        assert con.execute("SELECT 1").fetchone() == (1,)
