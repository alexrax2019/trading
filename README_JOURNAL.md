This workspace contains an options simulation journal and a small utility `journal_summary.py`.

Usage:

- Print summary and write cleaned CSV:
  python journal_summary.py --write-clean

- Export an HTML report and write cleaned CSV:
  python journal_summary.py --write-clean --export-html options_simulation_journal.html

- Replace the original CSV with cleaned CSV (creates a timestamped backup):
  python journal_summary.py --write-clean --replace-original

Notes:
- The script writes `options_simulation_journal.cleaned.csv` by default when `--write-clean` is used.
- The `--replace-original` flag will move the original to `options_simulation_journal.bak.<timestamp>` then move the cleaned CSV into its place.
