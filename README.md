# Banking CSV to QFX

[![tests](https://github.com/0xebjc/Banking-CSV-to-QFX/actions/workflows/tests.yml/badge.svg)](https://github.com/0xebjc/Banking-CSV-to-QFX/actions/workflows/tests.yml)

Convert bank CSV exports to QFX (Intuit OFX 1.0.2) for **YNAB Classic** /
Quicken import, with stable transaction IDs so re-imports don't duplicate.

For when your bank stops offering QFX downloads but still gives you CSV.

## Supported banks

- Bank of America — credit card
- USAA — checking, savings
- U.S. Bank — checking

## Install

Python 3.10+. No runtime dependencies.

```bash
git clone <repo-url>
cd Banking-CSV-to-QFX
cp src/accounts.ini.template accounts.ini   # then edit with your accounts
```

`accounts.ini` is gitignored.

## Usage

`src/` is the whole app — copy its contents wherever the app should
live (thumb drive, another PC; no `.git`, `wheels/`, or tests needed).
Everything then happens in that folder — no setup run, no folder
juggling:

```bash
# 1. Drop bank exports into the app's folder (any filename)
# 2. From that folder, run:
python convert.py          # or: python app.py for the GUI

# Regenerate every QFX from the archive (deterministic — same FITIDs):
python convert.py --rebuild

# Or convert a specific file anywhere:
python convert.py -f path/to/file.csv

# List supported banks:
python convert.py --list
```

Each run:

1. `accounts.ini` and every dropped `.csv` are checked first: each file
   is matched to an account, validated, and converted in memory. If
   anything is wrong, the problems are listed and **nothing is
   changed** (see below).
2. Any `.qfx` left in the folder from a previous run is moved into
   `2_qfx_backup_files/` — never deleted, just tidied out of the way.
3. The fresh `.qfx` files appear **right in the same folder**.
4. Only after its QFX is safely written is each source CSV moved into
   `1_downloaded_bank_files/` under its canonical name. A file leaves
   the folder **if and only if** it converted, so nothing ever silently
   disappears, and an accidental run never costs a re-download.

### What filenames work

**First, the account must already be in `accounts.ini`** — the matcher
needs something to match against. Once that's done, drop in whatever
filename your bank gave you; the matcher takes it from there.

The matcher pulls every digit-run of 4+ characters out of the filename
and looks for one that uniquely matches an Account Number in
`accounts.ini` (full equality, or right-aligned suffix at length 4+).
Filename casing doesn't matter; `.csv` and `.CSV` both work.

Examples that work:

```
April2026_1234.csv                          ← BofA-style, last-4
currentTransaction_1234.csv                 ← BofA's literal download name
bk_download_9988776655.csv                  ← USAA-style, full account
Checking - 9876_04-07-2026_05-11-2026.csv   ← U.S. Bank's literal format
2024_12_19_acct_1234.csv                    ← any prefix is fine
```

After a successful run, each becomes:

```
April2026_1234.csv
    → 20260507 - bofa_cc_1234_(April2026_1234).qfx                          (in the app folder)
    → 1_downloaded_bank_files/20260507 - bofa_cc_1234_(April2026_1234).csv  (original bank file)
```

The date prefix (`20260507`) comes from the file's modification time.
The bank's original filename is kept whole at the end of the new name
(nothing is parsed out of it). Header validation also runs before converting — a
file whose contents don't match the bank's expected CSV schema is
rejected even if the filename matches.

A run is **all-or-nothing**. Every file is matched, checked and converted
in memory first; if **any** file has a problem, every problem is listed
on screen (and in `logs/<timestamp>_run_errors.log`) and **no files are
written or moved** — not even the good ones. Fix or remove the reported
file and run again. `accounts.ini` is checked the same way at the start
of every run (misspelled bank, unknown account type, number shorter than
4 digits, the same number on two rows).

Rows the bank marks as pending are skipped and listed in the run output.
Any other row that can't be read (bad date, an amount that isn't a plain
number) fails its file rather than being dropped. Common reasons a file
is rejected:

- No digit run of 4+ characters in the filename
- Digits don't match any account in `accounts.ini`
- Digits suffix-match two or more accounts (ambiguous — rename with a
  longer suffix like `_56781234` to pin it down)
- File body doesn't match the expected CSV schema for that bank
  (e.g. the bank changed their export format)

`1_downloaded_bank_files/` is a permanent archive — nothing in the
conversion pipeline ever renames, modifies, or deletes anything in it
(the only way to empty it is the GUI's **Delete Downloads** button,
which asks for confirmation first and leaves all QFX files alone), and
`python convert.py --rebuild` can regenerate every QFX from it at any
time. `2_qfx_backup_files/` holds superseded outputs, one subfolder per
account, named date, then bank, type, last 4 digits and the bank's
original filename (`bofa_cc_1234/20260507 - bofa_cc_1234_(April2026_1234).qfx`;
a name already taken gets `_1`); it's always safe
to empty by hand (the GUI's **Open Backups** button opens it) — the app
never deletes anything in it.

> Upgrading from an older version? The first run automatically folds the
> old `downloaded/`, `csv_sources/`, and `qfx_converted_output/` folders
> into the new layout — archives keep their names, unprocessed drops get
> converted, old outputs land in `2_qfx_backup_files/`.

## `accounts.ini`

Three columns, plus an optional fourth. Comma, tab, or whitespace-aligned:

```
Bank,Account Type,Account Number
Bank of America,Credit Card,4111 2222 3333 4444
USAA,Savings,9988776655
USAA,Checking,12345678
```

- Spaces / dashes / parens in `Account Number` are stripped before matching.
- Bank and Type values are case-insensitive and accept aliases (`BofA`, `cc`,
  `checking-account`, etc. — see `banks.py`).

### Reissued account numbers (`Previous Account Number`)

If the bank reissues an account under a new number (card theft, fraud
replacement), add the old number in an optional fourth column instead of
adding a new row:

```
Bank,Account Type,Account Number,Previous Account Number
Bank of America,Credit Card,5000 6666 7777 8888,4111 2222 3333 4444
```

- Filename digits match against **either** number, so old archived files
  and new downloads both resolve to the same row (`--rebuild` keeps
  working).
- The generated QFX carries the **previous** number as its `ACCTID`. YNAB
  scopes duplicate detection to that id — if it changes, every
  overlapping transaction re-imports as a duplicate, so the tool keeps
  emitting the id YNAB originally learned.
- The column is optional per row; leave it empty for normal accounts. If
  an account is ever reissued again, keep the *original* number in this
  column — the emitted id must stay stable for the account's whole
  history in YNAB.

## Filename convention

Every file the app keeps — fresh QFX, QFX backups, saved bank downloads —
is named date first, then a space, a dash and a space:

`YYYYMMDD - <bank>_<type>_<last4>[_(<original name>)].csv` / `.qfx`

| Filename | Bank | Type | Rest |
| --- | --- | --- | --- |
| `20260507 - bofa_cc_1234.csv` | bofa | cc | last 4 |
| `20260507 - usaa_sa_5678_(bk_download_99988875678).csv` | usaa | sa | bank's own filename, kept whole |
| `20260507 - usbank_ca_9876_(current).qfx` | usbank | ca | with note |

Files named the older way (`20260507_bofa_cc_1234_(April2026).csv`) are
still read, and are renamed to this form on the next successful run.

Account suffix matching is right-aligned only (4+ digits). Re-importing the
same CSV produces the same `<FITID>` values, so YNAB de-duplicates correctly.

## Portable Windows build

`app.py` is a small tkinter GUI (drop files → click Convert) bundled
into a single self-contained `.exe` via PyInstaller. The `.exe` carries
its own Python interpreter and every dependency, so machines that run it
need **no Python installed** — just Windows.

### Build it (offline, on Windows)

The build runs on a Windows machine with Python 3.12 installed. The
resulting `.exe` runs on any Windows machine without Python.

**Install Python 3.11+** (one-time per build host):

1. Download `python-3.X.Y-amd64.exe` from
   [python.org/downloads](https://www.python.org/downloads/) — any
   version 3.11 or newer, 64-bit. (3.12 or 3.13 recommended.)
2. Run the installer with **"Add python.exe to PATH"** checked, then
   "Install Now". The installer also registers the `py` launcher,
   which `build.bat` uses to find the right Python automatically — so
   even if an older Python lingers on PATH, the build picks the newest.

   Silent equivalent:
   ```cmd
   python-3.X.Y-amd64.exe /quiet InstallAllUsers=0 PrependPath=1 Include_test=0
   ```

**Build:**

```cmd
cd Banking-CSV-to-QFX
build.bat       :: builds dist\BankingCSVtoQFX.exe (offline)
run.bat         :: alternative — launches the GUI from source (no build)
```

`build.bat` runs `python -m ensurepip`, installs build deps from `wheels/`
(offline — all transitives vendored), then runs PyInstaller. Output:
`dist\BankingCSVtoQFX.exe` (~20 MB).

**Distribute:** copy `BankingCSVtoQFX.exe` (plus a populated
`accounts.ini` if you have one — otherwise the app writes a starter on
first launch) onto removable media. That's it — the app builds
everything else on demand:

```
Banking-CSV-to-QFX/
├── BankingCSVtoQFX.exe         ← double-click to launch
├── accounts.ini
├── <drop bank CSVs here>       ← fresh .qfx files appear here too
├── 1_downloaded_bank_files/    ← originals, kept forever (auto-created)
└── 2_qfx_backup_files/         ← previous runs' QFX (auto-created)
    └── bofa_cc_1234/           ← one subfolder per account
```

### Refreshing the vendored wheels

Run on a machine with internet:

```bash
bash refresh_wheels.sh && git add wheels/ && git commit -m "Refresh wheels"
```

### Cross-build via GitHub Actions

`.github/workflows/build-exe.yml` runs PyInstaller on a hosted Windows
runner. Trigger via the Actions tab or by pushing a `v*` tag — the
`.exe` is uploaded as a workflow artifact and (on tag) attached to the
matching GitHub Release.

## Development

```bash
pip install -r requirements-dev.txt
pytest                                           # 177 tests, ~1 sec
git config --local core.hooksPath hooks          # opt-in pre-commit hook
```

Tests use synthetic data only — `tests/conftest.py` defines CSVs as Python
strings, each test runs in its own `tmp_path`. Real bank data in your
working copy is never touched.

### Adding a Bank

1. Write `src/parsers/<bank>.py` exposing `parse(csv_path) -> list[Transaction]`
   and `validate(csv_path) -> Optional[str]`.
2. Add a `BANKS` entry in `src/banks.py` with the parser, validator, ABA routing,
   FI ORG/FID (look up at [ofxhome.com](https://www.ofxhome.com/)), and a
   `bank_token` (e.g. `chase`, `wells`).
3. Add the bank to `BANK_ALIASES` so users can write `Chase` / `chase` /
   `JPMC` interchangeably in `accounts.ini`.

### Privacy

`.gitignore` blocks `*.csv`, `*.qfx`, `*.ofx`, `accounts.*`, and `secrets.*`
everywhere. Account numbers stay on disk locally and never enter version
control. If you accidentally commit one, rotate it and use `git filter-repo`
to scrub history.

### About QFX

QFX is Intuit's flavor of [OFX](https://www.ofx.net/) — open spec, two extra
optional tags. This tool writes QFX from scratch using the public spec; it
includes nothing from Intuit. Unaffiliated with any bank, with Intuit, or
with YNAB.

## License

MIT — see [LICENSE](LICENSE).
