import pytest

import database.database as db


@pytest.fixture(autouse=True)
def isolate_database(tmp_path, monkeypatch):
    """Give every test its own temporary SQLite database."""

    test_database_directory = tmp_path
    test_database_file = test_database_directory / "tasks.db"

    monkeypatch.setattr(
        db,
        "DATABASE_DIRECTORY",
        test_database_directory,
    )

    monkeypatch.setattr(
        db,
        "DATABASE_FILE",
        test_database_file,
    )

    db.initialize_database()