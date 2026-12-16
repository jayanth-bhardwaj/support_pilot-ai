# Troubleshooting Ingestion, Search, and Bulk Data Exports

## Knowledge Base Document Upload Limits and Formats

Admins can upload Knowledge Base files via the Admin Dashboard (`/admin`) or `POST /api/v1/documents/upload`. Supported file extensions are **`.pdf`, `.docx`, `.xlsx`, `.md`, `.markdown`, and `.txt`**.
- **Maximum File Size**: **25 MB** per uploaded file (enforced by the Nginx gateway `client_max_body_size 25m`).
- **Zero-Byte and Invalid Filenames**: Empty `0`-byte files, unsupported extensions (e.g., `.exe`, `.zip`, `.csv`), and path-traversal filenames are rejected immediately with HTTP `400` or `422`.

## Troubleshooting Failed Document Ingestion

Documents are processed asynchronously by the Redis ingestion worker (`supportpilot:ingestion_queue`). If a document transitions to status `failed`, check the `error_message` field on `GET /api/v1/documents/{document_id}`:
1. **Scanned PDFs with No Text Layer**: SupportPilot extracts embedded text using `pypdf` and does not run OCR on image-only PDFs. If a PDF is a scanned image, `Extracted document text is empty` is returned. Run OCR (such as Tesseract or Adobe Acrobat OCR) before re-uploading.
2. **Invalid UTF-8 Encoding**: `.md` and `.txt` files must be saved as valid UTF-8. Files encoded in legacy ISO-8859-1 or Windows-1252 with non-UTF-8 bytes fail with `Text file is not valid UTF-8`. Re-save as UTF-8 and upload again.
3. **Password-Protected or Corrupted Files**: Encrypted PDFs or password-locked DOCX/XLSX spreadsheets cannot be parsed by the worker; remove password protection before uploading.

## Why RAG Queries Return Out-of-Scope Refusals

SupportPilot uses hybrid search combining `BAAI/bge-small-en-v1.5` vector cosine similarity and PostgreSQL `ts_rank_cd` full-text search fused with Reciprocal Rank Fusion (RRF). Queries are refused (`refused: true`, `citations: []`) if:
- The maximum cosine similarity across completed documents falls below `RAG_SIMILARITY_THRESHOLD` (**`0.38`** default), or
- The document is still `pending`/`processing` (only `completed` documents are searchable), or
- The NLI entailment check (`cross-encoder/nli-deberta-v3-small`) determines the generated answer is not grounded in the retrieved chunks.

## Bulk Ticket and Analytics Exports

Admins can export tickets and RAG analytics logs in **CSV or JSON** format from **Admin Dashboard > Exports**. Synchronous exports are capped at **5,000 rows**. Larger exports run as asynchronous background jobs supporting up to **50,000 rows per export file**; when ready, a pre-signed download link is generated that remains valid for **24 hours**.
