# Client Thread Explorer

A single offline HTML page for exploring client email threads. It shows:
- client complaints, and how Cloudstaff answered each one: by email, call or meeting
- each message labelled as complaint, apology, churn threat or staff reduction
- reply-time metrics: overall, after a complaint, by client, by Cloudstaff sender, by topic and by region

It follows the house format in `.claude/skills/cs-dashboard`.

The built page embeds client email text and staff names. Keep it on OneDrive, and don't publish or upload it.

## Pages

| Page | What it answers |
|---|---|
| Overview | Median and mean reply time to client emails; reply time after complaints vs other emails; what clients complain about; the first response channel after a complaint |
| Complaints | Every confirmed complaint with its email reply time (exact or ≈ approximate), whether the reply apologised, days to a call or meeting, and the first channel. Click a row to open its thread |
| Thread view | The whole chain, message by message, labelled. Gap lines show the time between messages. Calls, meetings and tasks for the client are woven in by date. Pick from complaint threads, threads with LLM labels, or all threads with text. **Show labels** (hidden by default) opens the thread's LLM labels beside the conversation; see below |
| Clients | Per-client complaints, reply times (median, mean, after complaints) and median days between client emails. Click a row to open the timeline |
| Client timeline | Monthly client vs Cloudstaff emails with a complaints line, then every thread, meeting, call and task in date order |
| Response times | Median reply by topic and by region, and a table by Cloudstaff sender |
| Stats & method / QA | Definitions, a Mann-Whitney test (complaint replies vs other replies), and the source-to-page reconciliation |

## Refresh

Run these from the repo root with `.venv/Scripts/python.exe`. `<work>` is a scratch folder.

1. Rebuild the pipeline outputs into `<work>`. Steps a and b read the source workbook directly, so their `--src` defaults to the OneDrive `Hubspot 2026.xlsx`.
   - a. `data_engineering/hubspot/extract_email.py --out <work>/email.parquet`
   - b. `data_engineering/hubspot/extract_other.py --out-dir <work>/other`
   - c. `data_engineering/hubspot/threads.py --meta <work>/email.parquet --body <work>/email_body.parquet --out-dir <work>/threads`
   - d. `data_engineering/hubspot/signals.py --threads <work>/threads --out-dir <work>/signals`
   - e. `data_engineering/hubspot/complaints.py prep --signals <work>/signals --work <work>/cmp`
   - f. Have Claude agents classify `<work>/cmp/batches/*.jsonl` using `brief.md`, writing to `<work>/cmp/out/`.
   - g. `data_engineering/hubspot/complaints.py merge --work <work>/cmp`
   - h. `data_engineering/hubspot/timeline.py build --signals <work>/signals --threads <work>/threads --other <work>/other --out <work>/timeline`
   - i. `data_engineering/hubspot/catalog.py --signals <work>/signals --threads <work>/threads --out <work>/catalog`
2. `data_engineering/hubspot/explorer/prep_explorer.py --work <work> --out <work>/explorer.json [--labels <OneDrive>/work/full_run]`
   - `--labels` adds the thread labels from the full LLM run. Leave it out to build the page without them.
3. `.claude/skills/cs-dashboard/scripts/build_dashboard.py --template data_engineering/hubspot/explorer/explorer_template.html --data <work>/explorer.json --out "<OneDrive>/Data Engineering/Hubspot email analysis/{date}_Client_Thread_Explorer.html"`
4. `.claude/skills/cs-dashboard/scripts/check_page.py <built.html>` must print `errors: []` for every page.
5. `data_engineering/hubspot/explorer/verify_explorer.py <work>/explorer.json` prints the Overview numbers. Check that they match the page.

## LLM labels beside the thread

`--labels <full_run>` reads every `out/bNNN.jsonl` directly, so the page has every batch labelled so far, with no `merge` needed. It also adds the rule-based churn risk (`thread_sample.churn_risk()`).

- **Thread view:** the **Show labels** button in the conversation header splits the card in two. The conversation is on the left, and the labels panel is on the right:
  - summary, then churn risk with what it means
  - topic, subtopic, stage, outcome, sentiment, nature, confidence
  - each signal with its evidence quote
  - reduce reason and staff involved
  - the raw JSON as the model wrote it
- **Highlighting:** evidence quotes are highlighted in the messages. A quote that falls outside the trimmed message text is marked in the panel.
- **Persistence:** the toggle stays on when you switch threads.
- **Message text:**
  - Labelled threads embed `TEXT_LABELLED` (600) characters per message.
  - Messages of labelled threads with no complaint ship gzip + base64 and are unpacked in the browser on load (`DecompressionStream`). This needs a current Chrome, Edge, Firefox or Safari.
- **What the panel shows vs what the model read:** the labels come from the digest the model read (`batches/`). The left side shows the pipeline messages, which are the same messages, trimmed differently.
- **Size:** the build on 2026-12-07 with 10,305 labelled threads is 32 MB. Expect about 45 MB once all 443 batches are labelled.
- **`--scrub`:** also scrubs the summary, evidence and staff names, and the leak check covers them.

## Scrubbed view

**Not part of the routine refresh (decision 2026-12-04).** Build only the normal page. The option stays in place for a one-off request.

`prep_explorer.py --scrub` builds a second page, `{date}_Client_Thread_Explorer_scrubbed.html`, for wider sharing.
- **What it replaces:**
  - Message text, subjects, senders, quotes, and call and meeting notes go through `scrub.py`, with the same rules and placeholders as the LLM labelling run (`<CS_PERSON_n>`, `<CS_STAFF_n>`, `<CLIENT_PERSON_n>`, `<COMPANY>`).
  - Cloudstaff owners and repliers become placeholders.
  - Client names are dropped, so the page shows the MyStaff shortcode.
  - A last pass replaces any exact MyStaff client or trading name left in the text.
- **Leak check:** the build stops if any email, link, phone or client name is left.
- **Left in by decision (2026-12-03):** first names.
- **Mapping:** placeholders map back to people only through the local `people.parquet`, which is never embedded in the page.

Current build (2026-12-07), using `--work <OneDrive>/work/pipeline --cmp <OneDrive>/work/complaints_llm --labels <OneDrive>/work/full_run`: 2,069 complaints (153 raised by staff), 19,100 threads, 10,305 of them with LLM labels (batches b000–b228). 32 MB. The Complaints page can filter by who raised a complaint.

## Settings

The settings are at the top of `prep_explorer.py`:
- `TEXT_DEFAULT`, `TEXT_COMPLAINT`, `TEXT_REPLY`: how many characters of each message are embedded
- `ACT_WINDOW_DAYS`: how long after a complaint a call or meeting still counts as a response

Signature trimming is display-only (`trim_sig`).

## Known limits

- **Calendar hours, not business hours.** Cloudstaff senders are timed in Manila time. US accounts served on a US schedule look slower than they are.
- **Approximate reply times.** About 40% of complaint reply times are marked ≈. These come from the next Cloudstaff message in the thread, with no time-zone correction.
- **Date-only items.** Calls, meetings and tasks have a date only. So do messages that were never quoted with a header, which sort to the end of their day.
- **Keyword net.** Only messages that matched a keyword list were classified, so complaints phrased without those words are missed.
