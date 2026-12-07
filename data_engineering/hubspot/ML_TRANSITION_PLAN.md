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

## Phase 0: close out the LLM run

1. Finish the remaining waves. Run `full_run.py status` until it shows 443 done and 0 invalid.
2. Run an evidence-verbatim check across all `out/` files. `status` does not test it, and a few agents edited quotes after their own check.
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

The packages are already in `pyproject.toml`: scikit-learn, lightgbm and sentence-transformers. Train per label, from simple to stronger:

1. TF-IDF on subject and text, with logistic regression.
2. Sentence-transformer embeddings plus structural features, with logistic regression or LightGBM.
3. Only if 1 and 2 fall short: fine-tune a small transformer.

**Evaluation**, for each label:
- Agreement with the LLM labels on held-out clients: macro-F1, plus per-class recall for the rare signals.
- Accuracy against the human sample, compared directly with the LLM's accuracy from Phase 0.
- Calibration (reliability curve), so a predicted probability can be trusted when routing.
- A coverage curve: how much accuracy is kept when the classifier keeps only its top X% most confident threads.

**Gate:** for each label, accept the classifier where, at a useful coverage (say 70%+ of threads), its accuracy on the human sample is within an agreed margin of the LLM's. Phase 0 gives the numbers to pick the margin from.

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
| LLM pass | In-session Sonnet agents in waves, limited by the 5-hour spend limit | Claude API (Message Batches API, prompt caching for the brief), with schema validation and automatic retries. Needs an API key and sign-off (see decisions) |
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

1. **LLM in production:** Claude API with an API key, or keep in-session agents. This affects governance, since original email text would go to the API.
2. **Accuracy target per label,** and how much the classifier may trail the LLM.
3. **Refresh cadence:** daily, weekly or monthly. Also where the pipeline runs: a local scheduled task or a shared server.
4. **Human validation effort:** size of the Phase 0 sample with the rare-signal oversample, and who labels it.

## Rough order and effort

| Phase | Effort | Depends on |
|---|---|---|
| 0: close out the run | The remaining waves, plus 1–2 days, plus the user's validation time | — |
| 1: training table | 1–2 days | 0 |
| 2: baselines and evaluation | 3–5 days | 1, plus the human scores from 0 |
| 3: routing | 2–3 days | 2 |
| 4: production pipeline | 1–2 weeks | 3, plus decision 1 |
| 5: monitoring | 2–3 days, then ongoing | 4 |

Phases 1–2 can start on the ~10,300 threads labelled so far, to get early numbers, and be re-run on the full set once Phase 0 is done.
