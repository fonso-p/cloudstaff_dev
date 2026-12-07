# Data Engineering workbooks: catalog

Source folder: `OneDrive - Cloudstaff Pty Ltd\Desktop\Projects\Churn Analysis\Data Engineering` (17 files, checked 2026-12-02).

**Match** = rows where the Python rebuild gives the same value as the one Excel last saved in the file. It's checked only on cells that hold a formula; pasted values are left as they are.

## Summary

| Workbook | Calculated? | Calculated columns | Rows checked | Match | Script |
|---|---|---|---:|---|---|
| Absences | ✅ | Report Month, Month | 90,840 | ✅ 100% | [absences.py](absences/absences.py) |
| Client NPS | ✅ | Score, Detractor/Passive/Promoter flags | 877 | ✅ 100% | [client_nps.py](client_nps/client_nps.py) |
| Client Summary | ✅ | Added, Removed, Net, Current Staff Count (counts from Engagement List tab), Monthly / Current / Peak Segment | 100,221 | ✅ 100% | [client_summary.py](client_summary/client_summary.py) |
| Coaching Logs | ✅ | _Coaching Date, Client Shortcode (lookup to hidden Engagement List tab) | 2,614 | ✅ 100% | [coaching_logs.py](coaching_logs/coaching_logs.py) |
| Late Payments | ✅ | Mystaff Shortcode / Client name / Region (lookup to Mystaff tab), late-payment flag per month | 3,986 (4 year tabs, 59 columns) | ✅ 100% | [late_payments.py](late_payments/late_payments.py) |
| NCNS | ✅ | Report Month (both tabs, incl. hidden NCNS (2)) | 56,807 | ✅ 100% | [ncns.py](ncns/ncns.py) |
| PB4108 Disengagement 2020 onwards | ✅ | A–J: Year/Month/Date, Region, ShortCode, Client Name, Vol/Inv, UB Main Reason, UB Type, Master Reason | 2,550 (of 14,845) | ✅ 100% | [pb4108.py](pb4108/pb4108.py) |
| Staff NPS | ✅ | Month, CS/Client Promoter/Passive/Detractor flags | 12,310 (flags: 7,898) | ✅ 100% | [staff_nps.py](staff_nps/staff_nps.py) |
| StaffCentral 09142026 | ✅ | Tenure band | 21,427 | ✅ 100%¹ | [staffcentral.py](staffcentral/staffcentral.py) |
| Tardiness | ✅ | Reporting Month | 18,124 | ✅ 100% | [tardiness.py](tardiness/tardiness.py) |
| Dreampoints Client | — | none (pasted values) | 1,000 | n/a | — |
| Dreampoints Staff | — | none (pasted values) | 1,000 | n/a | — |
| Hubspot 2026 | — | none (pasted values; 4 tabs: call, task, meeting, email) | 416,338 | n/a | — |
| Monthly Staff Log Hours | — | none (pasted values) | 81,092 | n/a | — |
| Overtime | — | none (pasted values) | 93,560 | n/a | — |
| PB 0539.5 Blackflag | — | none (pasted values) | 168 | n/a | — |
| Staff Leave 2023-2026 | — | none (pasted values) | 307,335 | n/a | — |

**Progress: 10 of 10 workbooks with formulas are rebuilt and match Excel on 100% of formula rows. The other 7 have no formulas and are left alone.**

¹ Tenure uses `TODAY()`, so the check uses the date the file was last saved (2026-11-16). Run the script with `--as-of` to recalculate for another date.

## Things to know

- **Links to other files:** only PB4108 has them. These are live formulas, not pasted text; the values in the file are Excel's saved copy from the last link refresh. Every other workbook is self-contained.
  - K:CP on rows 14781–14814 (the 34 newest tickets) read `Sheet1` of `Disengagement Ticket PB4108.xlsx` on Clarence's OneDrive (`New UberTicket Files 2024/Client Success/`). Rows above them are pasted values.
  - Reference!A2:C2 reads `MyStaff` in `Mystaff Template.xlsx` on the Data & Analytics SharePoint site (`Reports/Mystaff/`).
  - These cells are copies of other files, not calculations, so they weren't rebuilt; the scripts use their saved values as inputs.
- **Formulas on only some rows:** in PB4108, only 2,550 of 14,845 rows still have formulas (the rest are pasted). H, I and J use three formula versions: v1 on older tickets (keyword-based), v3 on form-era tickets (follows the form's decision tree), and v2 (`=AL`) on 55 rows. The script detects which version each row uses and applies that version only to that row. Staff NPS R:W have formulas on 7,898 of 12,310 rows.
- **Excel behaviour kept on purpose:**
  - Text matches ignore upper/lower case.
  - Lookups take the first match.
  - A blank cell counts as 0 in arithmetic, and number-like text is turned into a number (Late Payments Terms is stored as text on the 2024 tab).
  - In Staff NPS, a score of 0 (or out-of-range values like 100 and 255) is in no group, not a Detractor.
  - In Client Summary, Current Segment comes from the client's last row and Peak Segment looks 200 rows ahead. Both depend on the sheet being sorted by client and then by month. The largest client has 83 rows, so the 200-row lookahead never cuts anything off.
- **Data issues spotted:**
  - Client NPS: 2025-2H and 2026-1H hold the same 69 responses; the 2025-2H copies have a blank ID.
  - Dreampoints Client and Staff each hold exactly 1,000 rows, which suggests an export row limit.
  - Overtime has `Count` and `LOOKUP` columns that are pasted values now; they may once have been formulas.
  - Coaching Logs: 27 rows have no engagement on the coaching date ("Not Found").
  - Hubspot 2026: the file is 811 MB, and about 3.2 GB of that is email text once unzipped. Tabs: data call (20,384 rows), data task (11,745), data meeting (14,271) and data email (369,938). Every tab has timestamp, owner_id, Username and engagement_type, plus its own subject/title/text columns. The filter on data email stops at row 295,610, so rows added since then sit outside it. Loading it with pandas or openpyxl will be slow and memory-heavy; read it in chunks or export each tab to CSV/Parquet first.
    - [hubspot/extract_email.py](hubspot/extract_email.py) streams the data email tab to Parquet in under a minute. It writes two files: metadata plus `body_chars` (5 MB), and `row, body` (590 MB).
    - data email has no email_text cell on rows 273,112–292,288. That is all 19,177 rows dated 1–15 Sept 2026.
    - 32,655 bodies are the literal text `(blank)`. Line breaks are stored as `_x000D_`.
    - Bodies are capped at Excel's 32,767-character cell limit, counting each `_x000D_` as one character. About 38.8k bodies (11%) are at or near the cap; 28.7k are exactly 32,759 characters long, so they are cut off. The newest message survives, but older quoted history is lost. (Rechecked 2026-12-03; an earlier note said 13.5k.)
    - [hubspot/threads.py](hubspot/threads.py) splits each logged email into its individual messages using the quoted From/Sent headers, then links emails that share a message into threads. On the 2026 data that gives 429k unique messages in 165k threads. Template text is not used for linking. View a thread with [show_thread.py](hubspot/show_thread.py).
    - [hubspot/clients.py](hubspot/clients.py) matches email domains to MyStaff clients (`Data superset/MS_Client_details.csv`). It covers 81% of external messages and 872 of 1,362 active clients. The `prefix` tier is lower confidence.
    - [hubspot/signals.py](hubspot/signals.py) produces timezone-corrected reply times, apology types and complaint keyword candidates. [hubspot/extract_other.py](hubspot/extract_other.py) exports the call, task and meeting tabs.
    - Pipeline order: extract_email.py and extract_other.py, then threads.py, signals.py, complaints.py (`prep`, agents, `merge`, `sample`, `score`), timeline.py, catalog.py, export.py. Outputs go to `Data Engineering/Hubspot email analysis/` on OneDrive.
    - [complaints.py](hubspot/complaints.py) has Claude agents classify the client complaint candidates, with no API key. The run on 2026-12-02 confirmed 2,069 of 3,840 candidates as complaints. A blind second judge on a different model agreed on complaint or not for 95.4% of a 217-message sample; there are no human labels yet.
    - [timeline.py](hubspot/timeline.py) links calls, meetings and tasks to clients by JR number, the person's name or the client name. It links 44% of meetings, 19% of tasks and 11% of calls; most calls are sales prospecting.
    - [catalog.py](hubspot/catalog.py) assigns each thread a topic from its subject line, and marks a thread `worthwhile` when a client is matched, both sides wrote, it has 3+ messages and it isn't mass mail. That covers 19.3k threads, 48% of all messages and 858 active clients.
    - [hubspot/explorer/](hubspot/explorer/README.md) builds the Client Thread Explorer, an offline HTML page that shows complaints, the responses to them, and reply times. Since 2026-12-07 it can also show each thread's labels from the full LLM run beside the conversation. It is written to the OneDrive `Hubspot email analysis` folder. The README lists the refresh steps.
    - [hubspot/scrub.py](hubspot/scrub.py) removes personal data from thread digests before any LLM sees them.
      - Regexes catch emails, links, domains, phones, PH government IDs and account numbers.
      - A dictionary of the people in the email headers covers full names anywhere, and first names, surnames and Cloudstaff handles/nicknames within the threads they take part in.
      - Client company names are replaced too.
      - A final spaCy NER layer catches remaining person names.
      - Each person becomes a stable placeholder (`<CS_PERSON_12>`, `<CLIENT_PERSON_7>`). The mapping stays local in `people.parquet`.
      - On the 434-thread sample, no emails, links or phones survive. spaCy-detected person mentions fell from 5,729 to about 400, mostly false hits and common-word names left on purpose.
      - Labels on scrubbed text agree with Sonnet as well as labels on the original text did.
    - [hubspot/thread_sample.py](hubspot/thread_sample.py) has the AI read and label a sample of whole threads (`prep`, `merge`), and `compare` measures two labelling runs against each other.
    - Five owner_ids each have two usernames that differ only in case (e.g. paulbur / PaulBur). Eight rows are `(blank)` in every text column.
  - Client Summary: 287 shortcodes on its Engagement List tab have no rows in the summary. It's also a newer snapshot (dated 11152026) than the Engagement List inside Coaching Logs.

## Running

```
python data_engineering/<folder>/<script>.py               # rebuild + check against Excel
python data_engineering/<folder>/<script>.py --out x.xlsx  # also write the rebuilt table(s)
```

Shared helpers (sheet reading, Excel-style comparisons, the check) are in [_xl.py](_xl.py). Close the workbook in Excel before running, or the read may fail.
