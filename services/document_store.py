"""SQLite document storage. Only the upload path opens a writable connection."""
import re
import sqlite3
from contextlib import contextmanager, closing
from pathlib import Path

import config
from services.errors import InputError

ARTICLE = re.compile(r"^\s*Статья\s+(\d+(?:\.\d+)*)(?:\.|\s|$)\s*(.*)$", re.IGNORECASE)


@contextmanager
def connection(path=None, *, write=False):
    path = Path(path or config.DATABASE_PATH).resolve()
    if write:
        path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path if write else path.as_uri() + "?mode=ro",
                                 uri=not write, timeout=10)) as db:
        db.row_factory = sqlite3.Row
        db.create_function("fold", 1, str.casefold, deterministic=True)
        db.execute("PRAGMA foreign_keys=ON")
        if not write:
            db.execute("PRAGMA query_only=ON")
        with db:
            yield db


def initialize(path=None):
    with connection(path, write=True) as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS documents (
                id INTEGER PRIMARY KEY, title TEXT NOT NULL, filename TEXT NOT NULL,
                text TEXT NOT NULL, uploaded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS articles (
                id INTEGER PRIMARY KEY, document_id INTEGER NOT NULL REFERENCES documents(id),
                number TEXT NOT NULL, heading TEXT NOT NULL, text TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS articles_document ON articles(document_id);
        """)


def split_articles(text):
    sections = []
    number, heading, lines = "", "Преамбула", []
    for line in text.splitlines():
        match = ARTICLE.match(line)
        if match:
            if lines:
                sections.append((number, heading, "\n".join(lines)))
            number, heading = match.groups()
            heading = heading or f"Статья {number}"
            lines = []
        lines.append(line)
    if lines:
        sections.append((number, heading, "\n".join(lines)))
    if not any(number for number, _, _ in sections):
        return [("", f"Фрагмент {i // 8000 + 1}", text[i:i + 8000])
                for i in range(0, len(text), 8000)]
    return sections


def add_document(title, filename, text, path=None):
    if not title.strip() or len(title) > 250 or not text or len(text) > config.MAX_DOCUMENT_CHARS:
        raise InputError("Некорректное название или размер документа.")
    initialize(path)
    with connection(path, write=True) as db:
        document_id = db.execute(
            "INSERT INTO documents(title, filename, text) VALUES (?, ?, ?)",
            (title.strip(), filename[:255], text)).lastrowid
        sections = split_articles(text)
        db.executemany("INSERT INTO articles(document_id, number, heading, text) VALUES (?, ?, ?, ?)",
                       [(document_id, *section) for section in sections])
    return document_id


def documents(path=None):
    with connection(path) as db:
        return [dict(row) for row in db.execute("""
            SELECT d.id, d.title, d.filename, d.uploaded_at, COUNT(a.id) AS articles
            FROM documents d LEFT JOIN articles a ON a.document_id=d.id
            GROUP BY d.id ORDER BY d.id DESC
        """)]


def document(document_id, path=None):
    with connection(path) as db:
        row = db.execute("SELECT * FROM documents WHERE id=?", (document_id,)).fetchone()
        if row is None:
            raise InputError("Документ не найден.")
        return dict(row)
