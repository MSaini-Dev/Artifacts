"""Archive an Arya SQLite store and reset only its historical tables."""

import argparse
import hashlib
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path


HISTORY = frozenset({
    "api_call_log", "api_call_logs", "api_http_logs", "api_response_parser_logs",
    "tool_execution", "tool_execution_logs", "tool_audit", "orchestration_event",
    "agent_specialist_checkpoint", "agent_run_state", "conversation", "conversations",
    "interactive", "interaction", "interactions", "iteration", "iterations",
    "brain_log", "router_log", "recovery_log", "find_best_api", "decide", "wait",
})


def _ident(value):
    return '"' + value.replace('"', '""') + '"'


def _counts(conn):
    tables = conn.execute("SELECT name FROM sqlite_schema WHERE type='table'").fetchall()
    return {
        name: conn.execute(f"SELECT count(*) FROM {_ident(name)}").fetchone()[0]
        for (name,) in sorted(tables)
        if not name.startswith("sqlite_")
    }


def _schema(conn):
    return conn.execute("SELECT type, name, sql FROM sqlite_schema ORDER BY type, name").fetchall()


def _check_integrity(conn):
    if conn.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise RuntimeError("SQLite integrity check failed")


def archive_history(database: Path, archive_root: Path):
    database = database.resolve(strict=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    output = archive_root.resolve() / stamp
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    backup = output / "API_Store.archive.db"

    with closing(sqlite3.connect(database.as_uri() + "?mode=rw", uri=True, timeout=5)) as active:
        active.execute("PRAGMA foreign_keys=ON")
        active.execute("BEGIN IMMEDIATE")
        try:
            before = _counts(active)
            schema = _schema(active)
            selected = {name for name in before if name.lower() in HISTORY}
            if not {"Conversation", "API_Call_Log"} <= selected:
                raise ValueError("This database does not match the Arya activity schema")
            # The reserved write lock keeps the read-only backup and the reset
            # on the same committed snapshot while other writers are blocked.
            with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as source:
                with closing(sqlite3.connect(backup)) as archive:
                    source.backup(archive)
                    _check_integrity(archive)
                    if _counts(archive) != before or _schema(archive) != schema:
                        raise RuntimeError("Archive differs from the active snapshot")

            # Fail closed if a retained table has a cascade or a trigger could
            # touch data outside the explicitly verified history table set.
            for name in set(before) - selected:
                for fk in active.execute(f"PRAGMA foreign_key_list({_ident(name)})"):
                    if fk[2].lower() not in HISTORY:
                        continue
                    if active.execute(
                        f"SELECT 1 FROM {_ident(name)} WHERE {_ident(fk[3])} IS NOT NULL LIMIT 1"
                    ).fetchone():
                        raise RuntimeError(f"Preserved table depends on history: {name}")
            if any(kind == "trigger" for kind, _, _ in schema):
                raise RuntimeError("Triggers require manual review before clearing history")

            active.execute("PRAGMA defer_foreign_keys=ON")
            old_violations = set(active.execute("PRAGMA foreign_key_check"))
            for name in sorted(selected):
                active.execute(f"DELETE FROM {_ident(name)}")
            after = _counts(active)
            if any(after[name] != (0 if name in selected else count) for name, count in before.items()):
                raise RuntimeError("Unexpected row counts after the reset")
            if set(active.execute("PRAGMA foreign_key_check")) - old_violations:
                raise RuntimeError("Reset created a foreign key violation")
            _check_integrity(active)

            with backup.open("rb") as stream:
                checksum = hashlib.file_digest(stream, "sha256").hexdigest()
            manifest = {
                "source": str(database),
                "backup": str(backup),
                "sha256": checksum,
                "archived_rows": {name: before[name] for name in sorted(selected)},
                "active_rows": {name: after[name] for name in sorted(selected)},
                "preserved_row_counts": {name: before[name] for name in before if name not in selected},
            }
            (output / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
            active.commit()
        except BaseException:
            active.rollback()
            raise
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("archive_root", type=Path)
    args = parser.parse_args()
    print(json.dumps(archive_history(args.database, args.archive_root), indent=2))


if __name__ == "__main__":
    main()
