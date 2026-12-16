# Hybrid RAG Evaluation Benchmark Report

- **Corpus Directory:** `evaluation/data/kb_corpus` (7 documents, 59 chunks)
- **QA Dataset:** `evaluation/data/rag_eval_qa.jsonl` (64 queries: 54 in-scope, 10 out-of-scope)
- **Embedding Model:** `BAAI/bge-small-en-v1.5`
- **LLM Provider / Model:** `hf` / `Qwen/Qwen2.5-0.5B-Instruct`
- **NLI Faithfulness Model:** `cross-encoder/nli-deberta-v3-small`

## Aggregate Metrics

| Metric | Value |
| --- | ---: |
| Recall@5 (in-scope) | 1.0000 |
| Precision@5 (in-scope) | 0.7000 |
| MRR (in-scope) | 1.0000 |
| In-Scope Answered Rate | 0.7037 (38/54) |
| Citation Accuracy (answered in-scope) | 1.0000 |
| Faithfulness (NLI entailment, answered in-scope) | 0.7659 |
| Out-of-Scope Refusal Rate | 1.0000 (10/10) |
| Avg Latency (ms) | 19698.91 |
| P95 Latency (ms) | 45290.84 |
