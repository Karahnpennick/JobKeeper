"""Database helpers: opening a connection and creating/upgrading tables.

The app uses SQLite, a database stored in one file. The file's location
comes from app.config["DATABASE"] so tests can point it at a temporary
file instead of your real data.
"""
import sqlite3

from flask import current_app


def get_db():
    """Open a connection to the database.

    row_factory = sqlite3.Row lets us read columns by name
    (row["company"]) instead of by position (row[1]).
    Use it as `with get_db() as db:` so changes are committed automatically.
    """
    connection = sqlite3.connect(current_app.config["DATABASE"])
    connection.row_factory = sqlite3.Row
    return connection


def add_missing_columns(db, table, columns):
    """Add any columns that don't exist yet (a tiny "migration").

    Older copies of job_tracker.db were created before some columns
    existed. CREATE TABLE IF NOT EXISTS won't change an existing table,
    so we check which columns are there and ALTER TABLE for the rest.
    Your existing data is kept.
    """
    existing = {row["name"] for row in db.execute(f"PRAGMA table_info({table})").fetchall()}
    for name, column_type in columns:
        if name not in existing:
            db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {column_type}")


def init_db():
    """Create the tables if they don't exist, then add any newer columns."""
    with get_db() as db:
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS applications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                company TEXT NOT NULL,
                role TEXT NOT NULL,
                status TEXT NOT NULL,
                location TEXT,
                date TEXT,
                salary TEXT,
                color TEXT,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS resumes (
                user_id INTEGER PRIMARY KEY,
                resume_json TEXT NOT NULL,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );
            """
        )
        # Profile fields added to users after the first version
        add_missing_columns(db, "users", (
            ("phone", "TEXT"),
            ("location", "TEXT"),
            ("headline", "TEXT"),
            ("website", "TEXT"),
            ("linkedin", "TEXT"),
            ("profile_picture", "TEXT"),
        ))
        # Newer application fields:
        #   notes, job_url  - free-form notes and a link to the posting
        #   interview_at    - interview date/time, e.g. "2026-12-03T14:00"
        #   deleted_at      - when it was deleted. Deleting only sets this
        #                     ("soft delete") so the Undo button can bring it back.
        add_missing_columns(db, "applications", (
            ("notes", "TEXT"),
            ("job_url", "TEXT"),
            ("interview_at", "TEXT"),
            ("deleted_at", "DATETIME"),
        ))

        # One row each time an application's status changes, for the
        # history timeline: Saved (Nov 1) -> Applied (Nov 3) -> Interview (Nov 20)
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS status_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                application_id INTEGER NOT NULL,
                status TEXT NOT NULL,
                changed_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (application_id) REFERENCES applications(id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_history_application ON status_history(application_id);
            """
        )
        # Applications made before history existed get one starting entry:
        # their current status, dated when they were added.
        db.execute(
            """INSERT INTO status_history (application_id, status, changed_at)
               SELECT id, status, created_at FROM applications
               WHERE id NOT IN (SELECT application_id FROM status_history)"""
        )
