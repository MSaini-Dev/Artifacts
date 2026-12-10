import sqlite3
from pathlib import Path

from backend.scripts.archive_history import archive_history


def test_archive_retains_history_and_settings(tmp_path):
    database = tmp_path / "fixture.db"
    with sqlite3.connect(database) as conn:
        conn.executescript("""
            CREATE TABLE Conversation (ID INTEGER PRIMARY KEY, Title TEXT);
            CREATE TABLE API_Call_Log (ID INTEGER PRIMARY KEY, Conversation_Id INTEGER REFERENCES Conversation(ID) ON DELETE CASCADE);
            CREATE TABLE Agent_Profile (ID TEXT PRIMARY KEY, Name TEXT);
            CREATE TABLE permission_rules (ID INTEGER PRIMARY KEY, Rule TEXT);
            INSERT INTO Conversation VALUES (1, 'Fixture');
            INSERT INTO API_Call_Log VALUES (2, 1);
            INSERT INTO Agent_Profile VALUES ('assistant', 'Arya');
            INSERT INTO permission_rules VALUES (1, 'fixture policy');
        """)
    report = archive_history(database, tmp_path / "archive")
    assert report["archived_rows"] == {"API_Call_Log": 1, "Conversation": 1}
    assert report["active_rows"] == {"API_Call_Log": 0, "Conversation": 0}
    with sqlite3.connect(database) as active, sqlite3.connect(Path(report["backup"])) as archive:
        assert active.execute("SELECT * FROM Agent_Profile").fetchall() == [('assistant', 'Arya')]
        assert active.execute("SELECT * FROM permission_rules").fetchall() == [(1, 'fixture policy')]
        assert archive.execute("SELECT * FROM Conversation").fetchall() == [(1, 'Fixture')]
        assert archive.execute("PRAGMA integrity_check").fetchone() == ("ok",)
