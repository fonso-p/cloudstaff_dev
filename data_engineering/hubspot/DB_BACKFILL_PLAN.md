# HubSpot SQL database: backfill and replacement plan

*Written 2026-12-17. Nothing beyond the Sep 2026 pilot has been pulled. **Ask the user before running any query against the database.***

## 1. Why

The pipeline in this folder runs on one Excel export, `Hubspot 2026.xlsx`. A SQL Server mirror of HubSpot (Azure SQL) has the same records, plus the history and fields the export lacks.

Gaps the database closes:

| Gap in the Excel export | In the database |
|---|---|
| 1 Jan to 24 Nov 2026 only | Email from Mar 2019; calls, notes, tasks and meetings from 2013–14; up to date |
| No notes sheet | 59k notes since 2021 |
| Dates only (they are UTC dates) | Exact UTC timestamps |
| No to/cc, direction, thread ID or company | `email_direction`, `email_to_email`, `email_cc_email`, `email_thread_id`, company links to `Company.shortcode` |
| Bodies cut at 32,767 chars (38.8k emails) | `nvarchar(max)`, so nothing is cut (largest about 990k chars) |
| No text for 1–15 Sep 2026 | Text present for 90% of those emails |
| About 32k bodies that read "(blank)" | 17.2k of 19.8k checked in Sep have text |
| `_x000D_` noise in 79% of bodies | Clean text |
| Repeated owner/title/day records collapsed (Sep tasks: 1,912 kept of 6,414) | Every record |
| Client found only by sender domain or JR number | Company link on 83–96% of activities |

Gaps the database does **not** close:
- Some emails have no body row:
  - 8–27% a month from Oct 2023 to May 2024 (worst: Dec 2023 27%, Apr 2024 26%);
  - 8–13% a month from Dec 2025 to Sep 2026, falling to about 5% from Oct 2026;
  - under 3% in other months.
- There is no Owners table. Map `owner_id` to a username from the Excel; owners who left before 2026 stay unmapped.
- Interview calls are linked to the candidate, not a company. Keep the JR-number link for those.
- The staff roster and staff links for 2021–25 come from StaffCentral and the SC Engagement List, not HubSpot.

## 2. Source

- **Connection:** `.env` holds `HUBSPOT_SERVER`, `HUBSPOT_DATABASE`, `HUBSPOT_USERNAME` and `HUBSPOT_PASSWORD`.
- **Driver:** `pymssql`, in the project dependencies. Only the legacy "SQL Server" ODBC driver is installed, and it does not work with Azure SQL.

**Tables used:**

| Table | Rows | Key columns |
|---|---|---|
| `dbo.Engagements` | 2.43M | `EngagementId` (clustered primary key), `engagement_type`, `[timestamp]`, `owner_id`, plus 350 columns per type |
| `dbo.EngagementsEmailText` | 1.45M | `EngagementId` (primary key), `email_text` |
| `dbo.EngagementCompanyAssociations` | 2.09M | Primary key (`CompanyId`, `EngagementId`, `LabelEngagementCompany`) |
| `dbo.Company` | 233k | `CompanyId`, `CompanyName` (not `name`), `domain`, `website`, `shortcode`, `mystaff_active`, `active_mystaff_account` |

`engagement_type` values: `Email`, `Call`, `Task`, `Note`, `Meeting`, `Communication`, `PostalMail`.
- Incoming and outgoing email share the `Email` type; tell them apart with `email_direction` (`INCOMING_EMAIL` / `EMAIL`).
- `Communication` (about 2.9k rows) and `PostalMail` (14) are not pulled.

Gotchas:
- **Indexes:** there is an index on (`engagement_type`, `timestamp`), so filtering by type and date range is an index seek. The company-link table has no index starting with `EngagementId`, so pull it whole (about 11 seconds) and join locally. Never join it in per-row queries.
- **Text limit:** FreeTDS cuts `(n)varchar(max)` at about 64 KB unless `SET TEXTSIZE 2147483647` is run on connect. `extract.connect()` does this.
- **Length check:** compare text length in UTF-16 code units against `DATALENGTH/2`, not with Python's `len()`. Emoji count as 1 in Python and 2 in SQL Server, which gave 4,688 false alarms in the pilot.
- **Filter on date, not title:** lookups on owner, date and title took 2–3 minutes each.

## 3. How the pulls are split

- **Code:** `src/cloudstaff_dev/hubspot_db/` (`extract.py`, `__main__.py`).
  - **Note:** it is committed on branch `hubspot-db-icp-catalog` (commit 6480ed4), not on this branch.
  - Bring it to this branch, or merge, before running from here.

| Kind | engagement_type | One query covers | Saved as |
|---|---|---|---|
| email | `Email` (joined to `EngagementsEmailText`) | **7 days** (`CHUNK_DAYS = {"email": 7}`); the last chunk of a month is shorter | `raw/email/YYYY-MM.parquet` |
| call | `Call` | **1 calendar month** | `raw/call/YYYY-MM.parquet` |
| meeting | `Meeting` | 1 calendar month | `raw/meeting/YYYY-MM.parquet` |
| task | `Task` | 1 calendar month | `raw/task/YYYY-MM.parquet` |
| note | `Note` | 1 calendar month | `raw/note/YYYY-MM.parquet` |
| company links | — | whole table | `raw/company_links.parquet` |
| company | — | whole table, key columns only | `raw/company.parquet` |

How a pull runs:
- **Month boundaries** are UTC calendar months on `[timestamp]`, `>= start AND < next start`, ordered by (`timestamp`, `EngagementId`).
- **Storage:** `paths.LOCAL / "hubspot_db" / "raw"`. That is local disk, not OneDrive or git, because it holds client email text. Files are Parquet with zstd compression.
- **Safe writes:** each file is written to a temp file, then renamed, so a failed pull never leaves half a file.
- **Manifest:** `raw/_manifest.jsonl` gets one line per pull: rows, truncated-text count, max timestamp, seconds, or an error.
- **Skipping:** a month is complete once it has been pulled after the month ended, and later runs skip it. The current month is re-pulled each run. `--force` re-pulls everything.
- **Failures:** a failed month is logged, the connection is reopened, and the run goes on. The exit code is 1 if anything failed.
- **Progress:** a line every 5,000 rows.

CLI (from the repo root):
```
.venv\Scripts\python.exe -m cloudstaff_dev.hubspot_db sql --kind email          # print the query, no DB
.venv\Scripts\python.exe -m cloudstaff_dev.hubspot_db status                    # months on disk, failures
.venv\Scripts\python.exe -m cloudstaff_dev.hubspot_db pull --from 2026-01 --to 2026-12 [--kinds email call ...] [--force]
.venv\Scripts\python.exe -m cloudstaff_dev.hubspot_db links
.venv\Scripts\python.exe -m cloudstaff_dev.hubspot_db companies
```

## 4. Pilot: Sep 2026 (done 2026-12-17)

**Pull:** 32 minutes in total.

| Kind | Rows | Seconds | Per row |
|---|---|---|---|
| email | 39,538 | 1,316 | 33 ms |
| call | 3,366 | 315 | 94 ms |
| meeting | 1,531 | 37 | 24 ms |
| task | 6,414 | 121 | 19 ms |
| note | 298 | 55 | 185 ms |

- The company links and the Company table took 11 and 6 seconds.
- On disk: emails 204 MB; everything else under 25 MB.

**Compared with the Excel for Sep:**
- Excel records found in the database: email 99.6%, call 100%, meeting 99.8%, task 100%.
- Excel dates match the database's UTC dates in every matched record.
- On the 9,382 email pairs with a unique owner/subject/day, the bodies are identical once `_x000D_` is removed. 29 differ, and only by one apostrophe.
- Records only in the database are mostly repeats the Excel collapsed. 42% of database-only emails have no owner.

**Mapping Excel rows to `EngagementId` (Sep emails):**
- **Tier 1:** owner, subject and day unique: 55%.
- **Tier 2:** repeated, settled by an identical body: 21%.
- **Tier 3:** repeated with no body to compare, settled by order: 23%. **Unreliable**: order agrees with the body match only 30% of the time. 96% of tier 3 falls on 1–15 Sep, which has no Excel text.
- Unmatched: 0.4%. No `EngagementId` was assigned twice.

**Effect on threads and labels:**
- 99.3% of labelled threads with Sep rows map fully.
- Pipeline `thread_id` matches HubSpot `email_thread_id` one to one for about 96% of threads.
- No labelled thread contains a 1–15 Sep or "(blank)" row.
- 24.6% of the 19,907 labelled threads contain an email cut at the Excel limit.

## 5. Phases

Pilot rates suggest about **5.5 hours for 2026** and **about 23 hours for 2021–2025**. Calls (94 ms per row) and notes (185 ms) cost more per row than emails; see §7.

| # | Phase | Covers | Estimate | Output |
|---|---|---|---|---|
| 1 | **Replace the 2026 Excel data** | `pull --from 2026-01 --to 2026-12`, then `links` and `companies` | ~5.5 h; emails ~4.3 h | `raw/*/2026-*.parquet` |
| 2 | **Map 2026 rows and carry the labels over** | Excel `row` → `EngagementId` by tier (§6) → pipeline `thread_id` → `email_thread_id`; remap `labels.parquet`, `labels/*.json` and the validation workbooks | 1–2 h compute | `row_map_2026.parquet`, thread map, unmapped report |
| 3 | **Port the pipeline and rebuild 2026** | Move this folder's code into the package; add a `hubspot_db` adapter to `ingest_schema.py` (`raw_emails_v1`, `source_system="hubspot_db"`); re-run threads → signals → catalog → followup → client_context → staff_mentions → timeline → features | ~1 day | Rebuilt `work/pipeline` from the database, compared with the Excel build |
| 4 | **Backfill 2021–2025** | `pull --from 2021-01 --to 2025-12`, a year at a time, newest first, overnight | ~23 h | `raw/*/2021-*..2025-*` |
| 5 | **Rebuild 2021–2025** | Phase 3 code on the history; staff roster and links need StaffCentral and SC Engagement List history | ~1 day | Multi-year threads, signals, timeline |
| 6 | **Label 2021–2025** | Tier 1 classifier trained on the 19,907 labels (`ML_TRANSITION_PLAN.md`), with an LLM only for uncertain threads. In-session agents cannot cover about 1M emails. | Decide with the user | Labels for 2021–2025 |
| 7 | **Monthly top-ups** | `pull --from <current month> --to <current month>`; earlier months are skipped automatically | Minutes | Current data |

After each pulled year, run a validation report:
- rows per month per kind against the Q4/Q5 counts (§8),
- `EngagementId` uniqueness,
- share of emails with a body,
- share linked to a company and to a shortcode,
- manifest failures.

Then build the DuckDB `activities` view over the files.

## 6. Mapping rules (Excel to database)

- **Keys:**
  - Excel: `owner_id`, the subject or title lower-cased with non-alphanumerics removed, and the UTC date.
  - Database: the same, built from `[timestamp]`.
- **Order of matching:**
  1. Unique key on both sides.
  2. Identical cleaned body: `_x000D_` removed, whitespace collapsed; "(blank)" counts as empty. A body cut by the Excel matches when it is a prefix of the database body.
  3. **Do not match by order.** Where all candidates share one `email_thread_id`, map at thread level only. Otherwise leave the row unmapped and report it.
- **Labels:** move thread-level labels to the HubSpot `email_thread_id`. Where one pipeline thread spans 2+ HubSpot threads (about 3%) or the reverse (about 4%), keep the pipeline `thread_id` as the label key and record the set of `EngagementId`s.

## 7. Open questions

1. **Order:** 2026 first, as it replaces the Excel, or the backfill (2025 back to 2021) first?
2. **Relabelling:** relabel the 24.6% of labelled threads that included a truncated body, or keep their labels?
3. **New 2026 threads:** how to label them (1–15 Sep, "(blank)" bodies now filled, dropped repeats, 25 Nov onwards, clients the domain matching missed). Same LLM run or classifier?
4. **Call speed:** calls run at 94 ms per row. Test without `hs_call_summary`/`call_body`, or in weekly chunks, before the 368k 2021–25 calls (about 9.6 h).
5. **Staff history:** do StaffCentral and the SC Engagement List exports go back to 2021?
6. **Code location:** merge `hubspot-db-icp-catalog` and this branch (both start from `main`), or move the extractor onto this branch?

## 8. Reference counts (Q4/Q5, run 2026-12-17)

Activities per year (rows / share linked to a company / share linked to a company with a shortcode):

| Year | Email | Call | Meeting | Task | Note |
|---|---|---|---|---|---|
| 2021 | 155k / 82% / 28% | 60k / 89% / 11% | 8.9k / 92% / 59% | 60k / 41% / 5% | 12k / 84% / 18% |
| 2022 | 175k / 92% / 26% | 109k / 91% / 7% | 8.8k / 94% / 59% | 78k / 42% / 4% | 24k / 86% / 14% |
| 2023 | 207k / 83% / 42% | 136k / 91% / 4% | 18k / 72% / 52% | 58k / 31% / 4% | 10k / 76% / 25% |
| 2024 | 173k / 85% / 51% | 34k / 83% / 11% | 16k / 79% / 68% | 9.7k / 63% / 25% | 3.1k / 89% / 46% |
| 2025 | 296k / 93% / 46% | 29k / 91% / 12% | 19k / 92% / 79% | 17k / 76% / 15% | 5.2k / 89% / 18% |
| 2026 | 466k / 91% / 45% | 27k / 96% / 14% | 18k / 94% / 77% | 34k / 82% / 15% | 4.6k / 93% / 17% |

Monthly email counts and body coverage:
- Q4 output from 2026-12-17; rerun Q4 to refresh.
- Months with many emails missing a body row: Oct 2023–May 2024 (8–27%) and Dec 2025–Sep 2026 (8–13%).
