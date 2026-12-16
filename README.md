# SupportPilot AI

**Multi-Tenant Intelligent Customer Support & Knowledge Management Platform**

SupportPilot AI is a production-structured, multi-tenant customer support and knowledge management platform built with **FastAPI**, **PostgreSQL 16 + pgvector**, **Redis**, **LangGraph**, **Hugging Face Transformers / SentenceTransformers**, **scikit-learn**, and **React + TypeScript + Vite**. It ships with a full Docker Compose stack, a reproducible GitHub Actions CI pipeline, automated evaluation suites, and Google Colab T4 GPU notebooks for 7B-class open-weights benchmarking.

---

## Key Capabilities

1. **Multi-Tenant Isolation & RBAC**: Organization-scoped schema (`organization_id` foreign keys on all tenant tables), JWT authentication (`PyJWT` + Argon2 via `pwdlib[argon2]`), three-tier RBAC (`admin`, `agent`, `customer`), inactive-user lockout, and cross-tenant `404` / `403` isolation guarantees.
2. **Async Document Ingestion & Hybrid pgvector RAG**: Background Redis worker ingesting `.pdf`, `.docx`, `.xlsx`, `.md`, `.markdown`, and `.txt` uploads; local embeddings via `BAAI/bge-small-en-v1.5` (384-d normalized vectors); hybrid search combining HNSW cosine similarity + PostgreSQL `ts_rank_cd` full-text search via Reciprocal Rank Fusion (`RRF`); exact source citations; NLI entailment verification (`cross-encoder/nli-deberta-v3-small`); and out-of-scope refusal enforcement.
3. **Swappable `LLMProvider` Abstraction (Zero Fake Fallbacks)**: Unified `LLMProvider` interface defaulting to local Hugging Face inference (`Qwen/Qwen2.5-0.5B-Instruct` on CPU/CI, `Qwen/Qwen2.5-7B-Instruct` 4-bit on Colab T4 GPU) with environment-swappable `OpenAIProvider` (`LLM_PROVIDER=openai`) and `GeminiProvider` (`LLM_PROVIDER=gemini`)—and zero regex or canned-string fallbacks.
4. **Automated Ticket Triage & Model Comparison**: Predicts `category`, `priority`, `sentiment`, `intent`, `department`, and `summary` using either a fast `scikit-learn` TF-IDF + LogisticRegression baseline or structured `LLMProvider.generate_json(...)` classification, benchmarked on a deterministic 70/30 stratified split.
5. **LangGraph AI Agent with PostgreSQL-Checkpointed HITL**: Restricted 5-tool allow-list (`search_docs`, `check_ticket`, `recommend_department`, `create_ticket`, `escalate`), deterministic `guard_node` blocking disallowed actions, and PostgreSQL-persisted `AsyncPostgresSaver` interrupts requiring explicit `admin`/`agent` approval before executing `create_ticket` or `escalate`.
6. **Web UI & Admin Dashboard**: React SPA served via Nginx reverse-proxying `/api/` to FastAPI, covering user Q&A + AI Agent chat, ticket triage & management, HITL approval queues, KB document uploads, and an Admin Dashboard backed by PostgreSQL metrics (`rag_query_logs`, `llm_usage_logs`, `conversations`, `tickets`).

---

## System Architecture

```text
+-----------------------+       HTTP (:3000)       +-------------------------+
|   React + Vite UI     | -----------------------> | Nginx Gateway (/api/*)  |
+-----------------------+                          +------------+------------+
                                                                |
                                                                v
+-----------------------+      asyncpg / psycopg   +-------------------------+
| Redis Ingestion Queue | <----------------------> |   FastAPI Backend API   |
|     (redis:7-alpine)  |         BLPOP            |  Auth | RAG | LangGraph |
+-----------+-----------+                          +------------+------------+
            |                                                   |
            v                                                   v
+-----------------------+                          +-------------------------+
| Async Ingestion Worker| -----------------------> | PostgreSQL 16 + pgvector|
| PDF/DOCX/XLSX/MD/TXT  |   Embeddings + TSVECTOR  | Tenants | Chunks | HITL |
+-----------------------+                          +-------------------------+
```

---

## Multi-Tenant Isolation & RBAC

Every database table except `organizations` carries `organization_id` (`UUID`, `ON DELETE CASCADE`) and every query filters strictly by `current_user.organization_id` extracted from the verified JWT:

| Role | KB Docs Upload/Delete | KB Read & RAG Query | Tickets | AI Agent & HITL Approvals | User Mgmt & Admin Dashboard |
| --- | :---: | :---: | --- | --- | :---: |
| `admin` | Yes | Yes | All org tickets | Use agent + Approve/Reject HITL | Yes |
| `agent` | Denied (`403`) | Yes | All org tickets | Use agent + Approve/Reject HITL | Denied (`403`) |
| `customer` | Denied (`403`) | RAG query only | Own tickets only | Use agent; Approve/Reject denied (`403`) | Denied (`403`) |

- Self-registration (`POST /api/v1/auth/register`) only allows `customer`; supplying `admin` or `agent` returns `403 Forbidden`.
- Cross-tenant resource lookups by UUID return `404 Not Found` to avoid ID existence leakage, while mismatched client-supplied `organization_id` values return `403 Forbidden`.

---

## Hybrid RAG Pipeline & Out-of-Scope Refusal

1. **Ingestion (`backend/worker/main.py`)**: Uploaded files are saved under `./data/uploads/<org_id>/` with sanitized filenames and pushed to Redis (`supportpilot:ingestion_queue`). The worker extracts text (`pypdf`, `python-docx`, `openpyxl`, UTF-8), splits into overlapping chunks (`CHUNK_SIZE=500`, `CHUNK_OVERLAP=80`), embeds via `BAAI/bge-small-en-v1.5`, and stores `VECTOR(384)` + `TSVECTOR` rows in `document_chunks`.
2. **Hybrid Retrieval (`backend/app/services/rag.py`)**: Executes pgvector cosine distance search and PostgreSQL `ts_rank_cd` full-text search over `documents.status = 'completed'` for the caller's tenant, fusing ranks with Reciprocal Rank Fusion (`RRF_K = 60`) while preserving raw cosine similarity (`1.0 - cosine_distance`) as the citation score.
3. **Grounded Generation & Refusal**:
   - Rejects immediately if `max_cosine_similarity < RAG_SIMILARITY_THRESHOLD` (`0.38` default).
   - Prompts `LLMProvider` with strict context-only grounding and `[Source N]` citations.
   - Verifies answer entailment against retrieved chunks using `cross-encoder/nli-deberta-v3-small` (`0=contradiction, 1=entailment, 2=neutral`; label index `1 >= 0.35`).
   - On refusal, returns `refused: true`, `citations: []`, and logs the unresolved query for the Admin Dashboard.

---

## Swappable `LLMProvider`

All LLM calls route through `backend/app/services/llm/factory.py` (`get_llm_provider()`), configured via environment variables:

| `LLM_PROVIDER` | Implementation | Default Model | Notes |
| --- | --- | --- | --- |
| `hf` (default) | `HFLocalProvider` | `Qwen/Qwen2.5-0.5B-Instruct` | Local CPU/CI execution with singleton `asyncio.Lock` + `asyncio.to_thread` |
| `openai` | `OpenAIProvider` | `gpt-4o-mini` | Requires `OPENAI_API_KEY` |
| `gemini` | `GeminiProvider` | `gemini-2.0-flash` | Requires `GEMINI_API_KEY` |

`generate_json` strips markdown code fences, validates against Pydantic schemas, and performs at most 1 corrective retry before raising an explicit error.

---

## LangGraph AI Agent & Human-in-the-Loop (HITL)

The agent (`backend/app/services/agent/graph.py`) uses `AsyncPostgresSaver` (`langgraph-checkpoint-postgres`) keyed by `thread_id = str(conversation_id)`:

- **Explicit Tool Allow-List**: `search_docs`, `check_ticket`, `recommend_department`, `create_ticket`, `escalate`.
- **Deterministic Guard Node**: Any planned action outside the allow-list (e.g., `run_sql`, `delete_database`, `refund_payment`) is blocked before execution and recorded in `blocked_actions`.
- **HITL Checkpointing**: `create_ticket` and `escalate` call LangGraph `interrupt(...)`, persist a `pending` `ApprovalRequest` in PostgreSQL, and set the conversation to `awaiting_approval` until an `admin` or `agent` submits `POST /api/v1/approvals/{approval_id}/decision` (`approved` or `rejected`).

---

## Web UI Routes

| Route | Access | Purpose |
| --- | --- | --- |
| `/login`, `/register` | Public | Organization signup, self-registration, JWT login, tenant/role badge |
| `/` | All authenticated | Hybrid RAG Q&A (citations & refusal banner) + LangGraph Agent Chat |
| `/tickets` | All authenticated | Submit & auto-classify tickets (`sklearn` / `llm`), inspect/update status |
| `/approvals` | `admin`, `agent` (view own for `customer`) | Approve or reject pending HITL `create_ticket` / `escalate` requests |
| `/admin` | `admin` only | 7 PostgreSQL analytics metrics + KB document upload & ingestion status |

---

## Benchmark Results

### 1. Ticket Classification Benchmark (Measured Local Run)

Measured via `python -m evaluation.benchmarks.run_classification_benchmark --dataset evaluation/data/tickets_dataset.jsonl --output-dir evaluation/reports` and recorded in `evaluation/reports/classification_benchmark.json`:

- **Dataset:** `evaluation/data/tickets_dataset.jsonl` (`180` samples total: `126` train / `54` test, deterministic 70/30 stratified split with `random_state=42`)
- **Local LLM Provider / Model:** `hf` / `Qwen/Qwen2.5-0.5B-Instruct` (CPU)
- **LLM Valid JSON Rate:** `79.63%` (`43/54`, `11` parse failures)

| Metric | scikit-learn (`TF-IDF + LogReg`) | Local HF LLM (`Qwen/Qwen2.5-0.5B-Instruct`) | Colab T4 GPU (`Qwen/Qwen2.5-7B-Instruct` 4-bit) |
| --- | ---: | ---: | ---: |
| Mean Accuracy | **0.9889** | 0.2111 | `[PENDING EXECUTION]` |
| Mean Macro-F1 | **0.9856** | 0.1979 | `[PENDING EXECUTION]` |
| Avg Latency (ms) | **2.67** | 13936.22 | `[PENDING EXECUTION]` |
| P95 Latency (ms) | **4.28** | 23946.69 | `[PENDING EXECUTION]` |

#### Per-Field Classification Breakdown (`evaluation/reports/classification_benchmark.json`)

| Field | `sklearn` Accuracy | `sklearn` Macro-F1 | Local `Qwen2.5-0.5B` Accuracy | Local `Qwen2.5-0.5B` Macro-F1 |
| --- | ---: | ---: | ---: | ---: |
| `category` | 1.0000 | 1.0000 | 0.3519 | 0.3346 |
| `priority` | 0.9444 | 0.9282 | 0.1296 | 0.0660 |
| `sentiment` | 1.0000 | 1.0000 | 0.0741 | 0.0598 |
| `intent` | 1.0000 | 1.0000 | 0.2778 | 0.2962 |
| `department` | 1.0000 | 1.0000 | 0.2222 | 0.2327 |

> **Key Takeaway:** On structured 5-field enterprise taxonomy triage, a domain-trained TF-IDF + LogisticRegression classifier achieves `0.9889` mean accuracy at `2.67 ms` average latency, whereas a compact `0.5B` CPU instruct model struggles with strict multi-enum schema adherence (`79.63%` valid JSON, `0.2111` accuracy). Use `evaluation/benchmarks/colab_ticket_classification.ipynb` on a Colab T4 GPU to evaluate `Qwen/Qwen2.5-7B-Instruct` (4-bit `bitsandbytes`).

---

### 2. Hybrid RAG Evaluation Benchmark (Measured Local Run)

Measured end-to-end against live PostgreSQL + pgvector (`evaluation/reports/rag_benchmark.json` and `evaluation/reports/rag_benchmark.md`):

- **Corpus:** `evaluation/data/kb_corpus` (`7` documents, `59` chunks)
- **QA Dataset:** `evaluation/data/rag_eval_qa.jsonl` (`64` queries: `54` in-scope, `10` out-of-scope)
- **Embeddings:** `BAAI/bge-small-en-v1.5`
- **Local LLM Provider / Model:** `hf` / `Qwen/Qwen2.5-0.5B-Instruct`
- **Faithfulness Judge:** `cross-encoder/nli-deberta-v3-small`

Reproduce locally against live PostgreSQL:

```bash
python -m evaluation.benchmarks.run_rag_benchmark \
  --corpus-dir evaluation/data/kb_corpus \
  --qa-file evaluation/data/rag_eval_qa.jsonl \
  --output-dir evaluation/reports
```

| Metric | Local PostgreSQL + `Qwen/Qwen2.5-0.5B-Instruct` | Colab T4 GPU (`Qwen/Qwen2.5-7B-Instruct` 4-bit) |
| --- | ---: | ---: |
| Recall@5 (in-scope) | **1.0000** | `[PENDING EXECUTION]` |
| Precision@5 (in-scope) | **0.7000** | `[PENDING EXECUTION]` |
| MRR (in-scope) | **1.0000** | `[PENDING EXECUTION]` |
| In-Scope Answered Rate | 0.7037 (`38/54`) | `[PENDING EXECUTION]` |
| Citation Accuracy (answered in-scope) | **1.0000** | `[PENDING EXECUTION]` |
| Faithfulness (NLI Entailment, answered in-scope) | **0.7659** | `[PENDING EXECUTION]` |
| Out-of-Scope Refusal Rate | **1.0000** (`10/10`) | `[PENDING EXECUTION]` |
| Avg Latency (ms) | 19698.91 | `[PENDING EXECUTION]` |
| P95 Latency (ms) | 45290.84 | `[PENDING EXECUTION]` |

> **Key Takeaway:** Hybrid pgvector + PostgreSQL FTS retrieval achieves perfect top-5 document recall (`1.0000`) and MRR (`1.0000`), while strict NLI entailment + similarity thresholding achieves `1.0000` out-of-scope refusal (`10/10`) and `1.0000` citation accuracy on answered queries (`0.7659` mean NLI faithfulness), at the cost of conservative refusal on `16/54` in-scope queries under the compact `0.5B` CPU model (`0.7037` answered rate). Use `evaluation/benchmarks/colab_rag_evaluation.ipynb` on a Colab T4 GPU to evaluate `Qwen/Qwen2.5-7B-Instruct` (4-bit `bitsandbytes`).

---

## Quickstart

### Option 1: Docker Compose (Full Stack)

1. Copy environment defaults (optional, compose provides working dev defaults):
   ```bash
   cp .env.example .env
   ```
2. Validate, boot, migrate, and verify all 5 services (`db`, `redis`, `api`, `worker`, `ui`):
   ```bash
   bash scripts/verify_compose.sh
   ```
3. Access the platform:
   - **Web UI:** `http://localhost:3000/` (Nginx health: `http://localhost:3000/health`)
   - **FastAPI Docs:** `http://localhost:8000/docs` (API health: `http://localhost:8000/health`)

### Option 2: Local Development (Python + PostgreSQL + Redis + Vite)

1. Start PostgreSQL (`pgvector/pgvector:pg16`) and Redis (`redis:7-alpine`):
   ```bash
   docker compose up -d db redis
   ```
2. Install Python dependencies and apply Alembic migrations:
   ```bash
   pip install -e ".[dev]"
   alembic upgrade head
   ```
3. Start the API and ingestion worker in separate terminals:
   ```bash
   uvicorn backend.app.main:app --host 0.0.0.0 --port 8000 --reload
   python -m backend.worker.main
   ```
4. Start the React UI dev server (use `npm.cmd` on Windows PowerShell if `npm.ps1` is blocked):
   ```bash
   cd ui && npm install && npm run dev
   ```
   *(If using an offline Hugging Face cache, export `HF_HOME="./.hf_cache"` and `HF_HUB_OFFLINE=1`.)*

### Option 3: Running the Test Suite

With `db` and `redis` running:

```bash
bash scripts/run_tests.sh
# Or directly:
python -m pytest tests -v
```

### Option 4: Google Colab T4 GPU Notebooks

Upload or open the notebooks in Google Colab with a **T4 GPU** runtime:
- **Ticket Classification (`Qwen/Qwen2.5-7B-Instruct` 4-bit):** `evaluation/benchmarks/colab_ticket_classification.ipynb` -> exports `evaluation/reports/classification_benchmark_colab_t4.json`
- **Hybrid RAG Evaluation (`Qwen/Qwen2.5-7B-Instruct` 4-bit + `BAAI/bge-small-en-v1.5` + `nli-deberta-v3-small`):** `evaluation/benchmarks/colab_rag_evaluation.ipynb` -> exports `evaluation/reports/rag_benchmark_colab_t4.json` and `.md`

---

## Repository Structure

```text
.
├── .github/workflows/ci.yml              # GitHub Actions CI (pgvector + Redis + Alembic + UI + pytest)
├── alembic/                              # Database migrations (0001..0004)
├── backend/
│   ├── app/
│   │   ├── api/                          # Health, Auth, Documents/RAG, Tickets, Agent/Approvals, Admin
│   │   ├── core/                         # Argon2 + PyJWT security & RBAC dependencies
│   │   ├── db/                           # Async SQLAlchemy 2.0 models (tenants, RAG, tickets, agent, usage)
│   │   ├── schemas/                      # Pydantic v2 request/response contracts
│   │   └── services/
│   │       ├── agent/                    # LangGraph state machine, tool allow-list, AsyncPostgresSaver
│   │       ├── classification/           # TF-IDF/LogReg & structured LLM ticket classifiers
│   │       ├── llm/                      # LLMProvider base, HFLocal, OpenAI, Gemini, usage logger
│   │       ├── embeddings.py             # BAAI/bge-small-en-v1.5 local sentence-transformers loader
│   │       ├── ingestion.py              # PDF/DOCX/XLSX/MD/TXT extraction, sanitization & chunking
│   │       └── rag.py                    # Hybrid pgvector + FTS (RRF), citations & NLI entailment
│   └── worker/main.py                    # Async Redis BLPOP ingestion worker
├── docker/                               # Dockerfiles (api, worker, ui) & pgvector init.sql
├── docker-compose.yml                    # Full 5-service stack (db, redis, api, worker, ui)
├── evaluation/
│   ├── benchmarks/                       # Classification & RAG CLI runners + Colab T4 notebooks
│   ├── data/                             # Synthetic ticket dataset, KB corpus (7 docs), RAG QA (64 pairs)
│   └── reports/                          # Measured JSON & Markdown benchmark reports
├── scripts/                              # run_tests.sh & verify_compose.sh (strict path quoting)
├── tests/                                # Black-box milestone pytest suites (m1_auth .. m5_eval_ci)
└── ui/                                   # React + TypeScript + Vite frontend + Nginx config
```
