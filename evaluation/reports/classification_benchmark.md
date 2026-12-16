# Ticket Classification Benchmark Report

- **Dataset:** `evaluation/data/tickets_dataset.jsonl`
- **Total samples:** 180
- **Train samples (70%):** 126
- **Test samples (30%, stratified, `random_state=42`):** 54
- **LLM Provider / Model:** `hf` / `Qwen/Qwen2.5-0.5B-Instruct`
- **LLM Valid JSON Rate:** 79.63% (43/54)

## Overall Comparison

| Metric | scikit-learn (TF-IDF + LogReg) | Local LLM (`generate_json`) |
| --- | ---: | ---: |
| Mean Accuracy | 0.9889 | 0.2111 |
| Mean Macro-F1 | 0.9856 | 0.1979 |
| Avg Latency (ms) | 2.67 | 13936.22 |
| P95 Latency (ms) | 4.28 | 23946.69 |

## Per-Field Breakdown

| Field | sklearn Accuracy | sklearn Macro-F1 | LLM Accuracy | LLM Macro-F1 |
| --- | ---: | ---: | ---: | ---: |
| `category` | 1.0000 | 1.0000 | 0.3519 | 0.3346 |
| `priority` | 0.9444 | 0.9282 | 0.1296 | 0.0660 |
| `sentiment` | 1.0000 | 1.0000 | 0.0741 | 0.0598 |
| `intent` | 1.0000 | 1.0000 | 0.2778 | 0.2962 |
| `department` | 1.0000 | 1.0000 | 0.2222 | 0.2327 |
