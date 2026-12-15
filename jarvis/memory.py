import sqlite3
from contextlib import closing
from pathlib import Path

DB = Path(__file__).resolve().parents[1] / "data" / "jarvis.sqlite3"


class Memory:
    def __init__(self, path=None):
        self.path = Path(path) if path is not None else DB
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS memories (id INTEGER PRIMARY KEY, "
                "content TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP)"
            )

    def save(self, content):
        content = content.strip()
        if not content:
            return "Enter text to remember."
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO memories(content) VALUES (?)", (content,))
        return "Memory saved."

    def search(self, query=""):
        terms = {word.casefold() for word in query.split()}
        with closing(sqlite3.connect(self.path)) as db:
            if not terms:
                return db.execute(
                    "SELECT id, content, created_at FROM memories ORDER BY id DESC LIMIT 8"
                ).fetchall()
            db.create_function("matches", 1, lambda value: any(term in value.casefold() for term in terms))
            return db.execute(
                "SELECT id, content, created_at FROM memories WHERE matches(content) ORDER BY id DESC LIMIT 8"
            ).fetchall()

    def get(self, memory_id):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute(
                "SELECT content FROM memories WHERE id = ?", (memory_id,)
            ).fetchone()

    def delete(self, memory_id, content):
        with closing(sqlite3.connect(self.path)) as db, db:
            return db.execute(
                "DELETE FROM memories WHERE id = ? AND content = ?", (memory_id, content)
            ).rowcount == 1
