# From LLM labelling run to production: ML classifiers + LLM for the hard cases

Plan for after the full LLM run (`FULL_RUN.md`) finishes. Read `HANDOFF.md` and `FULL_RUN.md` first.

## Goal

Label new HubSpot email threads on a schedule, cheaply and consistently:

- **Classifiers** handle the frequent, literal labels.
- **An LLM** handles the ambiguous labels, the rare churn signals, and any thread the classifier is unsure about.
- The output feeds the client × month roll-up, `export.py` and the explorer.

The ~19,900 LLM-labelled threads from the full run are the training set. The human validation sample is the ground truth both models are judged against.

## Which model owns which label (starting point; Phase 2 results decide)

| Label | Owner | Why |
|---|---|---|
| `topic`, `subtopic` (common ones), `topic_2` | Classifier, with the LLM for low-confidence threads | 14 frequent classes with literal wording |
| `nature` | Classifier | Mostly structural: sender sides, automated senders, Cloudstaff/client message mix |
| `stage` | Classifier | Topic plus lifecycle features (client age, seat changes) |
| `add_staff`, `replacement_staff`, `praise`, `urgent_request`, `payment_problem` | Classifier screen; the LLM confirms positives | Frequent enough to learn; the LLM confirm keeps precision |
| `outcome` | LLM, plus rule features | Depends on message order, who is waiting and the outside-thread note; agents' doubts cluster here |
| `competitor_or_insourcing`, `reduce_staff`, `reduce_reason`, `escalation_to_management`, `complaint`, `staff_concern` | LLM, after a high-recall classifier screen | Rare (competitor ~1%) and nuanced; these drive churn risk |
| `client_sentiment` | LLM | Tone; mild cases are hard |
| `evidence`, `staff_involved`, `summary` | LLM (or rules for `staff_involved` where a sender is a known staff email) | Must be written out |
| `churn_risk` | Rules (`thread_sample.churn_risk()`), unchanged | Derived from the labels, never predicted |

The screen-then-confirm pattern for rare signals is the same one `complaints.py` already uses: a keyword net, then an LLM confirms.

## Early baseline (2026-12-07, before the run finished)

`offload_baseline.py <full_run>`: TF-IDF on subject and text, logistic regression per label, trained on the 10,305 threads labelled so far (906 clients). It's tested on 2,077 threads from held-out clients (20%, split by client). These are agreement figures with the LLM, not accuracy against people: they measure how much of the LLM's work a classifier could take over.

**Multi-class labels.** "Kept" is the share of threads the classifier can label itself, taking its most confident first, while still agreeing with the LLM 90% (or 95%) of the time.

| Label | Classes | Agreement | Kept at 90% | Kept at 95% |
|---|---|---|---|---|
| `nature` | 6 | 86% | 92% | 76% |
| `topic` | 14 | 79% | 76% | 61% |
| `stage` | 7 | 74% | 49% | 27% |
| `client_sentiment` | 4 | 68% | 24% | 8% |
| `subtopic` | 71 | 61% | 22% | 14% |
| `outcome` | 6 | 52% | 1% | 1% |

**Signals as a screen.** "Cleared" is the share of threads the classifier can mark "no signal" while still catching 95% of the threads the LLM flagged.

| Signal | LLM rate | AUC | Cleared |
|---|---|---|---|
| `payment_problem` | 5.0% | 0.99 | 92% |
| `replacement_staff` | 3.7% | 0.95 | 82% |
| `staff_attendance_issue` | 4.5% | 0.96 | 81% |
| `staff_performance_issue` | 5.1% | 0.96 | 80% |
| `add_staff` | 5.3% | 0.93 | 70% |
| `reduce_staff` | 4.3% | 0.95 | 67% |
| `complaint` | 12.8% | 0.91 | 59% |
| `competitor_or_insourcing` | 0.9% | 0.87 | 60% |
| `escalation_to_management` | 1.4% | 0.88 | 43% |

Each churn signal can be screened well on its own, but the misses add up: a thread is cleared of **all** churn signals only 22% of the time. So the LLM still reads most threads unless the screen gets stronger.

**What it means:**
- `nature` and `topic` can move to a classifier now. `stage` and the frequent signals can be partly offloaded.
- `outcome`, `client_sentiment` and `subtopic` stay with the LLM until Phase 2 adds structural features and embeddings. Most of `outcome` depends on message order and who is waiting, which TF-IDF can't see.
- Averaged over the six labels, a classifier could take 44% of the label decisions at 90% agreement. The real gain comes from a slim LLM brief for the threads that still need the LLM (Phase 3).

**A complaint-only pipeline** (asked 2026-12-07) works as a cascade:
1. A weak, high-recall complaint classifier as the wide net (clears ~59% of threads at 95% recall, ~33% at 99%).
2. **A confirm step**, by the LLM or a stronger classifier, on what the net passes. The net's precision is low, so without this the topic and sentiment steps run on many threads that aren't complaints.
3. Focused classifiers for topic and sentiment on the confirmed complaints. Topic is ready; sentiment on complaints is mostly negative, so it's the severity that matters there and it needs checking against people.

## Phase 0: close out the LLM run

1. Finish the remaining waves. Run `full_run.py status` until it shows 443 done and 0 invalid.
2. Run `evidence_check.py <full_run>` across all `out/` files. `status` does not test it, and a few agents edited quotes after their own check. Known miss so far: b192 th 23775.
3. Run `thread_sample.py merge --out <full_run>` to write `labels.parquet`.
4. Freeze it as **dataset v1**: copy it to `work/datasets/labels_v1.parquet`, recording the brief version (v2.1, with the competitor wording change at b050), the batch range, and the counts per label.
5. Human validation:
   - Run `validate.py sample`.
   - **Extend the sample with an oversample of the rare signals** (competitor, reduce_staff, escalation, complaint). Otherwise 120 random threads will hold only one or two examples of each, too few to measure them.
   - The user fills it in, then run `validate.py score`. This gives the LLM's accuracy per label, which is the bar a classifier has to meet.
6. Settle the open questions logged in `FULL_RUN.md`: the competitor flags worth a look, and the staff-as-client roster misses.

**Gate:** dataset v1 is frozen, and there is a human-scored accuracy figure for every label.

## Phase 1: build the training table

One row per thread, in `work/datasets/train_v1.parquet`:

- **Text:** the unscrubbed digest from `batches/bNNN.jsonl`. Use the same text for every thread, even though waves 1–12 were labelled on scrubbed text, so the model sees one consistent input.
- **Structural features**, from `signals.py`'s `thread_summary.parquet` and the catalog:
  - message counts by side, and who sent the last message
  - whether the last client message was answered, and reply times
  - the outside-thread note: follow-up email, call or meeting, or nothing
  - share of date-only times, thread length, attachment or calendar-invite markers
- **Client context:** client age, seat count and change around the thread date, new or existing client. The existing-client question is the one agents most often guessed at for `add_staff`.
- **Labels** from dataset v1.

**Splits:**
- Group by client, so no client appears in both train and test.
- Also hold out the most recent months, to test how the models hold up on newer threads.

**Check:** compare label distributions between the scrubbed waves (b000–b119) and the original-text waves (b120+). A noticeable shift, for example in `staff_involved` or `nature`, means one part needs weighting down or relabelling.

## Phase 2: baseline classifiers

The packages are already in `pyproject.toml`: scikit-learn, lightgbm and sentence-transformers. Train per label, from simple to stronger. Every option runs locally, so no email text leaves the machine.

| # | Option | How | Strengths | Limits | Hardware |
|---|---|---|---|---|---|
| A | **TF-IDF + logistic regression** | Word and bigram counts on subject and text, one model per label. The early baseline above | Fast, transparent (top words per class), a CPU retrains it in minutes | Blind to message order and meaning; paraphrases and negations ("we won't be replacing her") get missed | CPU |
| B | **Embeddings + classifier** | A frozen sentence-transformer (e.g. `all-MiniLM-L6-v2`, or a stronger `bge`/`e5`/`gte` model) turns each message into a vector. Pool to one thread vector (mean, plus the last client message and the last Cloudstaff message on their own), add the structural features from Phase 1, then logistic regression or LightGBM per label | Captures meaning, not just words. The embeddings are computed once and reused for every label, and they also give similar-thread search for the explorer. Cheap to retrain | The encoder isn't tuned to this task; long messages are cut at the encoder's limit (often 256–512 tokens) | CPU works (embedding ~20k threads takes about an hour); a GPU makes it minutes |
| C | **Fine-tuned DistilBERT** (or a similar small encoder) | Fine-tune the whole encoder on the LLM labels: one shared encoder with a head per label (softmax for topic, stage, nature, outcome and sentiment; sigmoid per signal). Use class weights or oversampling for the rare signals | Usually the most accurate classifier per token of text; it learns this domain's wording. Runs fast once trained | **512-token input limit.** Many threads are longer, so feed the first message, the last 2–3 messages and the outside-thread note, or chunk and pool. A long-context encoder (e.g. ModernBERT, 8k tokens) avoids most of the cutting. Needs a GPU to train, and more care with tuning and calibration | GPU to train (a few hours on one consumer GPU); CPU is fine for inference |
| D | **Fine-tuned local LLM (Qwen)** | See "Local generative model" below. Not a classifier: it writes the full label JSON, including evidence and summary | The only local option that can produce the free-text fields (`evidence`, `summary`, `staff_involved`) and reason about `outcome` | Heaviest to run and to evaluate; it inherits Sonnet's mistakes | GPU to train and to serve |

**Order:** A is done. Run B next: it's cheap, and it shows how much meaning adds over word counts. Try C on the labels where B still falls short of the gate, most likely `subtopic`, `stage` and the churn signals. `outcome` probably needs the structural features (who wrote last, whether the last request was answered, the note) more than a better text model, so test B and C on it with those features added. If they still trail, leave it with the LLM.

**Combining:** B and C can feed the same router (Phase 3). A practical setup is C for the frequent labels plus B's embeddings as a high-recall screen for the rare churn signals.

**Evaluation**, for each label:
- Agreement with the LLM labels on held-out clients: macro-F1, plus per-class recall for the rare signals.
- Accuracy against the human sample, compared directly with the LLM's accuracy from Phase 0.
- Calibration (reliability curve), so a predicted probability can be trusted when routing.
- A coverage curve: how much accuracy is kept when the classifier keeps only its top X% most confident threads.

**Gate:** for each label, accept the classifier where, at a useful coverage (say 70%+ of threads), its accuracy on the human sample is within an agreed margin of the LLM's. Phase 0 gives the numbers to pick the margin from.

## Option: a local generative model in place of the Claude API (Qwen)

Added 2026-12-07 at the user's request. This option replaces the **LLM** side of the design (the hard labels, evidence and summary) with an open-weights model fine-tuned on the full run's labels and run on Cloudstaff's own hardware. The classifiers above stay as they are.

**Why consider it**
- **Governance.** Decision 1 is blocked on whether client email text may go to an external API. A local model keeps every email in-house. Check with IT and security first: some organisations restrict model weights by country of origin.
- **Cost.** After fine-tuning, the 10 KB brief is no longer needed in each prompt, and threads go one per call. The running cost is the GPU.
- **Fit.** The task is narrow and fixed: one thread in, one JSON object with a fixed schema out. Fine-tuned 7–14B models usually get close to a frontier model on this kind of task.

**How**
1. **Training data:** dataset v1 (Phase 0). Input: the thread digest (the same text as in Phase 1), with no brief or only a short one. Target: the label JSON line. Split by client, as everywhere else.
2. **Model:** a current Qwen instruct model in the 7–14B range, with enough context for long digests. Confirm the licence of the exact model (most Qwen releases are Apache 2.0).
3. **Fine-tune:** LoRA or QLoRA (e.g. with Hugging Face PEFT or Unsloth). This fits on one 24–48 GB GPU. Oversample the rare signals so the model sees enough of them.
4. **Serve:** vLLM or Ollama, with constrained JSON decoding against the schema so every output is valid.
5. **Evaluate:** the same per-label tables as Phase 2 (agreement with Sonnet on held-out clients and accuracy on the human sample), plus:
   - recall on the rare churn signals, reported separately
   - evidence quotes verbatim, using `evidence_check.py` (small models paraphrase more often)
   - a read-through of ~50 summaries

**Risks**
- **It learns Sonnet's mistakes.** Sonnet is the reference, not ground truth; only the human sample can show whether either model is right.
- **The rare signals have few examples:** competitor/insourcing is ~1% (~200 threads in the full run). A small model is most likely to be weak on exactly the signals that drive churn risk. Keep a fallback to a stronger model (the Claude API, or in-session agents) for threads where a churn signal fires or confidence is low.
- **Upkeep.** A model you host needs updates, serving and monitoring (Phase 5) like any other service.

**Gate:** on the human sample, the fine-tuned model is within the agreed margin of Sonnet on each LLM-owned label, and its recall on the churn signals is at least the recall of the Phase 2 screen plus fallback design.

## Phase 3: routing

For each thread:

1. Run the classifiers.
2. Send the thread to the LLM if any of these holds:
   - a classifier-owned label is below its confidence threshold
   - the churn-signal screen fires (tuned for recall: missing a churn signal costs more than an extra LLM call)
   - the thread needs `outcome`, `sentiment`, `evidence` or `summary`. That is every client-conversation thread, but they can share **a slim brief** that asks only for the LLM-owned fields and passes in the classifier's topic as context.
3. Merge the two sets of labels. Record each label's source (`classifier` or `llm`) and confidence on the row.

Set the thresholds per label on the held-out set, so that the accuracy of classifier-labelled threads meets the target.

**Measure:** the share of threads and of tokens that go to the LLM, compared with the full LLM run (~140k tokens per 45 threads).

## Phase 4: production pipeline

| Step | Today | Production |
|---|---|---|
| Extract | `extract_email.py` by hand | Scheduled extract of new or changed emails since the last run |
| Threads, signals, catalog, follow-up | Run by hand into `work/pipeline` | Incremental: only threads with new messages are rebuilt and relabelled |
| Classify | — | `classify.py`: loads the versioned models, writes predictions plus confidence |
| LLM pass | In-session Sonnet agents in waves, limited by the 5-hour spend limit | Claude API (Message Batches API, prompt caching for the brief), with schema validation and automatic retries. Needs an API key and sign-off (see decisions). Or a fine-tuned local Qwen model (see the option above), with the Claude API or agents as a fallback for churn signals |
| Merge | `thread_sample.py merge` | Same logic, plus per-label source and confidence |
| Outputs | `labels.parquet`, `export.py`, explorer | Client × month roll-up table, refreshed each run; joins to StaffCentral, PB4108 and staff NPS |

**Versioning:** each model is saved with its training-data version, brief version, label set, metrics and date. A brief change triggers relabelling of only the affected fields.

## Phase 5: monitoring

- **Audit sample:** each run, send a small random share (around 5%) of classifier-labelled threads to the LLM as well, and track agreement over time.
- **Drift:** watch weekly label distributions per label. Alert when a class share moves beyond normal variation.
- **Human check:** label a small sample each quarter, focused on churn signals.
- **Retrain:** when audit agreement drops below threshold, or each quarter, using the new LLM-confirmed labels as extra training data.

## Upstream fixes that help both models

These came up repeatedly in agent reports during the run:

- **Staff writing from client addresses.** The roster misses them, so threads show "client" where a staff member is writing. Better roster matching fixes `nature` and `staff_involved` at the source.
- **Date-only timestamps.** Messages logged with a date but no time leave their order within the day unknown, the biggest source of `outcome` doubt. Recover the time from quoted headers where possible.
- **New or existing client.** Add a client-status feature at the thread date from MyStaff seats. This settles most `add_staff` hesitation.

## Decisions needed from the user

1. **LLM in production:** Claude API with an API key, keep in-session agents, or a fine-tuned local model (Qwen). This affects governance: original email text would go to the API, but not to a local model.
   - **GPU access:** is there a GPU (on-prem or a cloud VM under Cloudstaff's account)? DistilBERT fine-tuning (option C) and the local LLM option need one; TF-IDF and embeddings (A, B) don't.
2. **Accuracy target per label,** and how much the classifier may trail the LLM.
3. **Refresh cadence:** daily, weekly or monthly. Also where the pipeline runs: a local scheduled task or a shared server.
4. **Human validation effort:** size of the Phase 0 sample with the rare-signal oversample, and who labels it.

## Rough order and effort

| Phase | Effort | Depends on |
|---|---|---|
| 0: close out the run | The remaining waves, plus 1–2 days, plus the user's validation time | — |
| 1: training table | 1–2 days | 0 |
| 2: baselines and evaluation | 3–5 days for A and B; add 3–5 days for C (DistilBERT) | 1, plus the human scores from 0; C needs a GPU |
| Local LLM option (Qwen) | 1–2 weeks for a pilot: fine-tune, serve, evaluate | 0 (dataset v1 and human scores), a GPU, IT/security sign-off |
| 3: routing | 2–3 days | 2 |
| 4: production pipeline | 1–2 weeks | 3, plus decision 1 |
| 5: monitoring | 2–3 days, then ongoing | 4 |

Phases 1–2 can start on the ~10,300 threads labelled so far, to get early numbers, and be re-run on the full set once Phase 0 is done. The early baseline above is the first of those numbers.
