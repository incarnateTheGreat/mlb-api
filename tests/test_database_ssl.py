"""DATABASE_SSL may only be turned off for a database on this machine."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app import database


@pytest.fixture
def engine_factory(monkeypatch):
    def use(url, ssl):
        settings = SimpleNamespace(database_url=url, database_ssl=ssl, debug=False)
        monkeypatch.setattr(database, "get_settings", lambda: settings)
        monkeypatch.setattr(database, "_engine", None)
        create = MagicMock(return_value=MagicMock())
        monkeypatch.setattr(database, "create_async_engine", create)
        monkeypatch.setattr("app.services.db_metrics.instrument", lambda engine: None)
        return create
    yield use
    database._engine = None


@pytest.mark.parametrize("url", [
    "postgresql://u:p@ep-x.neon.tech/mlb?sslmode=require",
    "postgresql://u:p@db.example.com:5432/mlb",
])
def test_plaintext_to_a_remote_database_is_refused(engine_factory, url):
    create = engine_factory(url, ssl=False)
    with pytest.raises(RuntimeError, match="localhost"):
        database.get_engine()
    create.assert_not_called()


@pytest.mark.parametrize("url, ssl", [
    ("postgresql://postgres@localhost:5433/pgv_test", False),
    ("postgresql://postgres@127.0.0.1:5433/pgv_test", False),
    ("postgresql://u:p@ep-x.neon.tech/mlb?sslmode=require", True),
])
def test_ssl_setting_reaches_the_driver(engine_factory, url, ssl):
    create = engine_factory(url, ssl=ssl)
    database.get_engine()
    assert create.call_args.kwargs["connect_args"] == {"ssl": ssl}
    assert create.call_args.args[0].startswith("postgresql+asyncpg://")
