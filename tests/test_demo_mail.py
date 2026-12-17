"""Product mail runs through the same local Gmail double as the full app."""

import pytest

from assistant import mail_copy, mail_view, mcp
from assistant.mcp import demo
from assistant.today import demo_mail, mira, morning
from assistant.tools import registry, store


@pytest.fixture
def profile(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".splash-mira").touch()
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "data/assistant.db")
    monkeypatch.setattr(store, "_db_ready", False)
    monkeypatch.delenv("ASSISTANT_DEMO_CALENDAR", raising=False)

    def make(persona):
        mira.seed(profile=persona)
        state = morning.access(store.DB_PATH).morning
        monkeypatch.setenv("ASSISTANT_TODAY", state.at[:10])
        return state

    return make


def test_product_mail_in_the_island_and_in_chat(tmp_path, profile):
    state = profile("demo-ren")
    demo_mail.seed(tmp_path, state)
    assert not morning.access(store.DB_PATH).morning.mail_available
    servers, problems = mcp.servers(tmp_path / "connections.json")
    assert not problems
    [server] = servers
    assert server.url is None and "gmail_double" in server.args
    assert str(demo.MAILBOX.resolve()) in server.args
    with mcp.connected(servers):
        mail_copy.sync()
        pip, theatre = mail_view.PROVIDER.list("all", None, None).items
        assert [i.fields["sender"] for i in (pip, theatre)] == ["Pip", "Oriole Theatre"]
        assert "6 tonight" in mail_view.PROVIDER.open(pip.ref.id)["text"]
        assert "4:30 pm" in mail_view.PROVIDER.open(theatre.ref.id)["text"]
        found = registry.run("find_emails", {"which": "unread"})
        assert found.data["shown"]["rows"] == [(pip.ref, 1)]
        assert "Soup at The Red Door" in found.data["details"]
        assert mail_view.PROVIDER.list("starred", None, None).items == (theatre,)


def test_never_seed_another_profile(tmp_path, profile):
    with pytest.raises(ValueError, match="Ren"):
        demo_mail.seed(tmp_path, profile("demo-nell"))
    assert not demo.MAILBOX.exists()


def test_never_replace_a_mailbox_or_mix_it_with_an_account(tmp_path, profile):
    state = profile("demo-ren")
    connections = tmp_path / "connections.json"
    connections.touch()
    with pytest.raises(ValueError, match="disconnected"):
        demo_mail.seed(tmp_path, state)
    assert not demo.MAILBOX.exists()
    connections.unlink()
    demo.MAILBOX.parent.mkdir(parents=True)
    demo.MAILBOX.write_text("existing")
    with pytest.raises(FileExistsError):
        demo_mail.seed(tmp_path, state)
    assert demo.MAILBOX.read_text() == "existing"
