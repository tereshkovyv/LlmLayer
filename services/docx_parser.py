import re
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from services.errors import InputError


WORD_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
MAX_XML_BYTES = 64 * 1024 * 1024


def normalize(text):
    return re.sub(r"\s+", " ", text).strip()


def extract_docx(upload, max_chars):
    """Extract DOCX body paragraphs, including table cells, in document order."""
    if not upload or not upload.filename or not upload.filename.lower().endswith(".docx"):
        raise InputError("Выберите DOCX-файл базового закона.")

    try:
        with ZipFile(upload.stream) as archive:
            info = archive.getinfo("word/document.xml")
            if info.file_size > MAX_XML_BYTES:
                raise InputError("Внутренний XML документа слишком большой.")
            root = ElementTree.fromstring(archive.read(info))
        body = root.find(f"{WORD_NS}body")
        if body is None:
            raise InputError("В DOCX не найдено основное содержимое.")

        paragraphs, size = [], 0
        for paragraph in body.iter(f"{WORD_NS}p"):
            pieces = []
            for node in paragraph.iter():
                if node.tag == f"{WORD_NS}t":
                    pieces.append(node.text or "")
                elif node.tag in (f"{WORD_NS}tab", f"{WORD_NS}br", f"{WORD_NS}cr"):
                    pieces.append(" ")
            text = normalize("".join(pieces))
            if not text:
                continue
            size += len(text) + bool(paragraphs)
            if size > max_chars:
                raise InputError(f"Текст DOCX превышает лимит {max_chars} символов.")
            paragraphs.append(text)
    except InputError:
        raise
    except (BadZipFile, KeyError, ElementTree.ParseError, OSError, RuntimeError, ValueError) as exc:
        raise InputError("Не удалось прочитать DOCX-файл.") from exc

    if not paragraphs:
        raise InputError("В DOCX не найден текст.")
    return "\n".join(paragraphs)
