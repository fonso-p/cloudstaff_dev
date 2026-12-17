# HubSpot labeller

A local page for hand-labelling the HubSpot email analysis datasets. It runs on this computer only (127.0.0.1), so no email text leaves it.

## Start it

Double-click `Label HubSpot data.cmd`. If you prefer the command line, run `python data_engineering/hubspot/labeler/labeler.py` from the repo root.

- The page opens in your browser. Keep the black window open while you label, and close it when you're done.
- Starting it again while it's already running just opens the page.

## What it labels

| Dataset | Workbook (OneDrive `Hubspot email analysis/`) | Score with |
|---|---|---|
| Client complaints | `Client complaints - validation sample.xlsx` | `complaints.py score --work <complaints_llm> --human <xlsx>` |
| Staff mentions | `Staff mentions - validation sample.xlsx` | `staff_mentions.py --work <pipeline> --score` |
| Thread labels | `Thread labels - validation sample.xlsx` | `validate.py score --split test` |
| Unmatched client domains | `Hubspot gaps readout.xlsx`, sheet `unmatched_domains` | `clients.py` reads `confirm_shortcode`. Then re-run the pipeline steps. |
| Competitor flags (and any other thread review) | `Thread review - <name>.xlsx` | Read the review columns |

If a workbook doesn't exist yet, the home page shows the command that creates it.

## Using it

- **Answer with the keyboard.** Each answer shows its key, and the keys apply to the question with the blue outline.
  - Tab moves to the next question.
  - Backspace clears the outlined question's answer.
  - Enter or → goes to the next row, and ← goes back.
  - Shift+S skips a row. Skipped rows wait under the "Skipped" filter.
- **Thread labels order:** the 162 `test`-split threads come first (rows 1–162), then the 204 `cal`-split threads. Finish the test rows first: they are the held-out gold set that `validate.py score --split test` reads.
- **Subtopic in Thread labels:** the subtopic list shows only the subtopics of the main topic you picked (plus `other`). Changing the main topic clears a subtopic that no longer fits.
- **Signals in Thread labels:** tick the signals the thread shows (keys 1–9), then press Enter. Every unticked signal is saved as N. Press 0 for "none of these".
- **Shortcodes in Unmatched domains:**
  - Type a shortcode or a client name. The list suggests matches from MyStaff.
  - Enter on an empty box takes the name-match suggestion.
  - `x` means not a client.
- **Show the whole thread** (button, or key T): every message of the thread, untrimmed, from `work/pipeline/signals/message_signals.parquet`. Each message shows only its own new words, without the quoted history.
  - Messages are oldest first, ordered by reply links before times (`msg_order.py`): each logged email lists its messages newest first, so a message always comes after the one quoted below it. Times then decide only what the links leave open (e.g. two replies to the same email). Times are in UTC (`signals.message_utc`); "(approx.)" means the sender's time zone was guessed. "(placed by reply order)" marks a time that is earlier than a message above it: the reply chain says it came later, so that time is probably off. "(time unknown)" means the export has only the date (the newest message of each logged email); such a message is never placed before the one it replies to. Loading the first thread takes about 10 seconds longer while the times and links are worked out.
  - The thread text shown on each row of Thread labels and Thread review (the LLM run's digest, copied into the workbook when it was built) is shown the same way. The workbook's own `thread` column is left as it is. Agents read this order from b369; b279–b368 were staged in plain UTC time order, so their digests can differ from what you see here.
- **After changing the tool's code, restart it:** close the black window, then double-click the .cmd. Double-clicking while it's still running only opens the page again.
  - The message being judged is highlighted, and the page scrolls to it. For staff mentions, the name is also marked in yellow wherever it appears.
  - The thread stays open as you move through rows. Press T again to hide it.
  - It's available on every dataset except domains.
- **The filter** (To do / All / Done / Skipped, plus stratum for Staff mentions) sets which rows Next moves through.
- **The squares under the top bar** show every row: green is done, amber is skipped. Click a square to jump to that row.
- **⚙ settings:**
  - Jump to the next row as soon as a row is complete.
  - Show the model's answer after you finish a row. This is off by default, which keeps the review blind.

## Where labels are kept, and how it stays up to date

Every answer is saved the moment you give it:
- in `Hubspot email analysis/labels/<dataset>.json`, the source of truth;
- in a flat `<dataset>.csv` beside it;
- in a daily backup under `labels/backup/`.

A few seconds after each save, the labels are also copied into the workbook's own label columns, so the scoring scripts work as before.

- **Excel open:** if a workbook is open in Excel, the copy waits. The page says "close Excel to copy in", and the copy happens once the workbook is closed, or the next time the tool starts.
- **Edits in Excel:** each time you open the tool, it re-reads every workbook. A label typed into the workbook in Excel is picked up.
- **Rebuilt workbooks:** rows are matched on their key (`id`, `thread_id`+`mkey`, `th`, `email_domain`). A rebuilt workbook gets its labels back. New rows show up as to do. Labels for rows that left the sheet are kept.

`python labeler.py status` prints progress per dataset and copies any waiting labels into the workbooks.

## Adding more data

- **More rows in an existing dataset:** rebuild or extend the workbook with its own script. Labels follow their keys.
- **A set of full-run threads to review**, for example the competitor flags:

  ```
  python data_engineering/hubspot/labeler/labeler.py make-threads --name "Competitor flags" --signal competitor_or_insourcing --threads 22129 133535 ...
  ```

  This writes `Thread review - <name>.xlsx` with the thread text and the LLM's evidence. Run it again with more ids to add threads to the same file. `--from-csv` takes a CSV with a `th` column, and `--signal` can be repeated.
- **A new kind of dataset:** add a builder to `datasets.py`. Or give any workbook in the folder a hidden `_labeler` sheet holding a JSON spec in A1, and the tool picks it up. ↻ "Look for new data" on the home page rescans the folder. The spec format is documented at the top of `datasets.py`.

## Files

- `labeler.py`: the server and the command line.
- `store.py`: the label store, and merging and copying labels into Excel.
- `datasets.py`: the dataset specs.
- `app.html`: the page.

To try the tool on copies, set `LABELER_HUB` to a folder with copies of the workbooks.
