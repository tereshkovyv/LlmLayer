"""Single implementation and shared argument validation for both transports."""
from typing import Annotated
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from services.document_store import connection
import sqlite3


class Args(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


PositiveId = Annotated[int, Field(gt=0, le=2**63 - 1)]


class FindArgs(Args):
    query: str = Field(max_length=250, description="Часть названия; пустая строка — список документов")


class SearchArgs(Args):
    document_id: PositiveId
    query: str = Field(min_length=1, max_length=250, description="Ключевое слово или номер статьи")
    limit: int = Field(default=5, ge=1, le=10)


class ArticleArgs(Args):
    document_id: PositiveId
    article_id: PositiveId
    offset: int = Field(default=0, ge=0, le=3_000_000)


SPECS = {
    "find_documents": (FindArgs, "Найти документы по названию и получить их ID."),
    "search_articles": (SearchArgs, "Найти статьи документа по ключевым словам или номеру; возвращает ID и фрагменты."),
    "get_article": (ArticleArgs, "Получить текст статьи по ID документа и статьи; offset позволяет дочитать длинную статью."),
}


def tool_schemas():
    return [{"type": "function", "function": {"name": name, "description": description,
             "parameters": schema.model_json_schema()}} for name, (schema, description) in SPECS.items()]


def error(message):
    return {"ok": False, "error": message}


def execute(name, arguments, path=None):
    if name not in SPECS:
        return error("Инструмент запрещён или не существует.")
    try:
        args = SPECS[name][0].model_validate(arguments)
    except ValidationError as exc:
        return error("; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()))
    try:
        with connection(path) as db:
            if name == "find_documents":
                rows = db.execute("SELECT id, title FROM documents WHERE instr(fold(title), ?) > 0 OR ? = '' ORDER BY id LIMIT 30",
                                  (args.query.casefold(), args.query)).fetchall()
                return {"ok": True, "documents": [dict(row) for row in rows]}
            if not db.execute("SELECT 1 FROM documents WHERE id=?", (args.document_id,)).fetchone():
                return error("Документ не найден.")
            if name == "search_articles":
                query = args.query.casefold()
                # Literal matching, not SQL wildcard or user-supplied SQL.
                rows = db.execute("""
                    SELECT id AS article_id, number, heading,
                    substr(text, max(1, instr(fold(text), ?) - 100), 500) AS snippet
                    FROM articles WHERE document_id=? AND
                    (number=? OR instr(fold(text), ?) > 0 OR instr(fold(heading), ?) > 0)
                    ORDER BY CASE WHEN number=? THEN 0 ELSE 1 END, id LIMIT ?
                """, (query, args.document_id, query, query, query, query, args.limit)).fetchall()
                return {"ok": True, "articles": [dict(row) for row in rows]}
            row = db.execute("""
                SELECT id AS article_id, number, heading, substr(text, ?, 24000) AS text,
                       length(text) AS total_chars FROM articles WHERE document_id=? AND id=?
            """, (args.offset + 1, args.document_id, args.article_id)).fetchone()
            if row is None:
                return error("Статья не найдена в указанном документе.")
            result = dict(row)
            if args.offset >= result["total_chars"]:
                return error("Смещение выходит за пределы статьи.")
            end = args.offset + len(result["text"])
            return {"ok": True, **result, "next_offset": end if end < result["total_chars"] else None}
    except sqlite3.Error:
        return error("Ошибка чтения базы данных.")
