import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


class Database:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        with self.transaction() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS documents (
                  kind TEXT NOT NULL, id TEXT NOT NULL, data TEXT NOT NULL,
                  PRIMARY KEY(kind,id)
                );
                CREATE TABLE IF NOT EXISTS requests (
                  actor TEXT NOT NULL, id TEXT NOT NULL, fingerprint TEXT NOT NULL,
                  status INTEGER NOT NULL, response TEXT NOT NULL,
                  PRIMARY KEY(actor,id)
                );
            """)

    @contextmanager
    def transaction(self):
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def get(db, kind, identifier):
        row = db.execute(
            "SELECT data FROM documents WHERE kind=? AND id=?", (kind, identifier)
        ).fetchone()
        return json.loads(row[0]) if row else None

    @staticmethod
    def put(db, kind, identifier, data):
        db.execute(
            "INSERT INTO documents VALUES(?,?,?) "
            "ON CONFLICT(kind,id) DO UPDATE SET data=excluded.data",
            (kind, identifier, encode(data)),
        )

    @staticmethod
    def list(db, kind):
        rows = db.execute("SELECT data FROM documents WHERE kind=? ORDER BY id", (kind,)).fetchall()
        return [json.loads(x[0]) for x in rows]
