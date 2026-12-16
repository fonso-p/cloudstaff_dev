# HubSpot Models (`data_engineering/hubspot/models/`)

Model training, dataset preparation, and benchmark scripts for the HubSpot Tier 1 / Tier 2 architecture (see `../PLAN.md`).
All model artifacts, cached embeddings, and training tables live in OneDrive (`Hubspot email analysis/work/datasets/` and `work/models/`) and are **never committed to git**.

## Scripts

| Script | Purpose | Status |
|---|---|---|
| `build_training_table.py` | Builds `work/datasets/train_v1.parquet` + manifest (full reply-ordered text + CRM header, `f_*` tabular features, `y_*` Schema v3 targets, `mask_*` regime masks, 70/15/15 client-grouped split, temporal holdout from `2026-09-15`). | Done (19,907 rows) |
| `offload_baseline.py` | **Model 1 (CPU baseline):** Leak-free TF-IDF (1–2 grams, train-only vocab) + Logistic Regression per label/signal; cutoffs chosen on `cal`, evaluated on `test`. | Done (`topic` 78.7%, `any_client_friction` AUC 0.925, clears 48.8% @ 94.7% recall) |
| `train_tier1.py` | **Model 2 (Tier 1 full-context LightGBM, Option 4a — `--round 1\|2\|3`):** 3-round full-context CPU pipeline (untruncated speaker views + multi-view LSA + Schema-v3 domain cues + speaker-aware OOF linear stacking + Stage-2 cross-target LightGBM + calibrated blend). Future GPU Option 4b (ModernBERT-8k) also lives here. | R3 Done on CPU (`topic` **84.4%**, `subtopic` **72.6%** [R2 73.2%], `nature` **86.5%**, `sentiment` **69.5%**, mean signal AUC **0.9438**, `any_client_friction` AUC **0.942** / holdout **0.9509**, clears **54.9%** @ 95.4% rec) |
| `local_llm.py` *(planned)* | **Tier 2 local GPU LLM:** Async vLLM batch client using `../schema_v3.py` constrained JSON decoding + automatic `evidence_check` retry. | Planned (on hold for GPU) |

## Usage (from repo root with `.venv/Scripts/python.exe`)

```powershell
# Rebuild training table
.venv\Scripts\python.exe data_engineering/hubspot/models/build_training_table.py

# Run Model 1 (TF-IDF + Logistic Regression baseline, CPU)
.venv\Scripts\python.exe data_engineering/hubspot/models/offload_baseline.py

# Run Model 2 (Full-context LightGBM, CPU — Rounds 1, 2, 3)
.venv\Scripts\python.exe data_engineering/hubspot/models/train_tier1.py --round 1
.venv\Scripts\python.exe data_engineering/hubspot/models/train_tier1.py --round 2
.venv\Scripts\python.exe data_engineering/hubspot/models/train_tier1.py --round 3
```
