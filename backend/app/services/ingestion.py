import hashlib
import re
from pathlib import Path

from docx import Document as DocxDocument
from openpyxl import load_workbook
from pypdf import PdfReader

from backend.app.config import settings

ALLOWED_EXTENSIONS: dict[str, str] = {
    ".pdf": "pdf",
    ".docx": "docx",
    ".xlsx": "xlsx",
    ".md": "markdown",
    ".markdown": "markdown",
    ".txt": "txt",
}


def sanitize_filename(filename: str | None) -> str:
    if not filename or not isinstance(filename, str):
        raise ValueError("Filename is required")

    raw_name = Path(filename.replace("\\", "/")).name.strip()
    if not raw_name or raw_name in {".", ".."} or set(raw_name) <= {"."}:
        raise ValueError("Invalid filename")

    sanitized = re.sub(r"[^A-Za-z0-9._-]", "_", raw_name)
    if not sanitized or sanitized in {".", ".."} or set(sanitized) <= {".", "_"}:
        raise ValueError("Invalid filename after sanitization")

    path_obj = Path(sanitized)
    if not path_obj.suffix:
        raise ValueError("Filename must include a supported extension")

    stem_core = path_obj.stem.strip("._")
    if not stem_core:
        raise ValueError("Filename stem cannot be empty")

    return sanitized


def resolve_file_type(filename: str) -> str:
    ext = Path(filename).suffix.lower()
    file_type = ALLOWED_EXTENSIONS.get(ext)
    if file_type is None:
        supported = ", ".join(sorted(ALLOWED_EXTENSIONS.keys()))
        raise ValueError(f"Unsupported file type '{ext}'. Allowed extensions: {supported}")
    return file_type


def compute_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def extract_text(file_path: str | Path, file_type: str) -> str:
    path = Path(file_path)
    if not path.is_file():
        raise ValueError(f"File not found at path: {path}")
    if path.stat().st_size == 0:
        raise ValueError("Uploaded file is empty (0 bytes)")

    try:
        if file_type == "pdf":
            reader = PdfReader(str(path))
            parts: list[str] = []
            for page in reader.pages:
                page_text = page.extract_text() or ""
                if page_text.strip():
                    parts.append(page_text.strip())
            extracted = "\n\n".join(parts)

        elif file_type == "docx":
            doc = DocxDocument(str(path))
            parts = [p.text.strip() for p in doc.paragraphs if p.text and p.text.strip()]
            for table in doc.tables:
                for row in table.rows:
                    row_cells = [cell.text.strip() for cell in row.cells if cell.text and cell.text.strip()]
                    if row_cells:
                        parts.append(" | ".join(row_cells))
            extracted = "\n".join(parts)

        elif file_type == "xlsx":
            wb = load_workbook(filename=str(path), data_only=True, read_only=True)
            try:
                parts = []
                for sheet in wb.worksheets:
                    sheet_rows: list[str] = []
                    for row in sheet.iter_rows(values_only=True):
                        values = [str(cell).strip() for cell in row if cell is not None and str(cell).strip()]
                        if values:
                            sheet_rows.append(" | ".join(values))
                    if sheet_rows:
                        parts.append(f"[Sheet: {sheet.title}]\n" + "\n".join(sheet_rows))
                extracted = "\n\n".join(parts)
            finally:
                wb.close()

        elif file_type in {"markdown", "txt"}:
            raw_bytes = path.read_bytes()
            try:
                extracted = raw_bytes.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise ValueError(f"Text file is not valid UTF-8: {exc}") from exc

        else:
            raise ValueError(f"Unsupported file_type: {file_type}")
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"Failed to extract text from {file_type} file: {exc}") from exc

    cleaned = extracted.strip()
    if not cleaned:
        raise ValueError("Extracted document text is empty")
    return cleaned


def chunk_text(
    text: str,
    chunk_size: int | None = None,
    chunk_overlap: int | None = None,
) -> list[str]:
    size = settings.CHUNK_SIZE if chunk_size is None else chunk_size
    overlap = settings.CHUNK_OVERLAP if chunk_overlap is None else chunk_overlap

    if size <= 0:
        raise ValueError("chunk_size must be positive")
    if overlap < 0 or overlap >= size:
        raise ValueError("chunk_overlap must be >= 0 and < chunk_size")

    normalized = re.sub(r"\r\n?", "\n", text).strip()
    if not normalized:
        return []

    if len(normalized) <= size:
        return [normalized]

    chunks: list[str] = []
    start = 0
    total_len = len(normalized)

    while start < total_len:
        end = min(start + size, total_len)
        if end < total_len:
            search_start = start + max(size // 2, 1)
            split_at = -1
            for sep in ("\n\n", "\n", ". ", " "):
                idx = normalized.rfind(sep, search_start, end)
                if idx != -1:
                    split_at = idx + (1 if sep == ". " else 0)
                    break
            if split_at > start:
                end = split_at

        chunk = normalized[start:end].strip()
        if chunk:
            chunks.append(chunk)

        if end >= total_len:
            break

        next_start = end - overlap
        if next_start <= start:
            next_start = start + 1
        while next_start < total_len and normalized[next_start].isspace():
            next_start += 1
        start = next_start

    return chunks
