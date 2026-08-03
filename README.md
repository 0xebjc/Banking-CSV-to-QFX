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

Python 3.9+. No runtime dependencies.

```bash
git clone <repo-url>
cd Banking-CSV-to-QFX
cp accounts.ini.template accounts.ini   # then edit with your accounts
```

`accounts.ini` is gitignored.

## Usage

```bash
# 1. Drop bank exports into ./downloaded/ (any filename)
# 2. Run:
python convert.py

# Or convert a specific file anywhere:
python convert.py -f path/to/file.csv

# List supported banks:
python convert.py --list
```

### What goes in `downloaded/`

**First, the account must already be in `accounts.ini`** — the matcher
needs something to match against. Once that's done, drop in whatever
filename your bank gave you; ingest takes it from there.

The matcher pulls every digit-run of 4+ characters out of the filename
and looks for one that uniquely matches an Account Number in
`accounts.ini` (full equality, or right-aligned suffix at length 4+).
Filename casing doesn't matter; `.csv` and `.CSV` both work.

Examples that work:

```
downloaded/April2026_1234.csv                          ← BofA-style, last-4
downloaded/currentTransaction_1234.csv                 ← BofA's literal download name
downloaded/bk_download_9988776655.csv                  ← USAA-style, full account
downloaded/Checking - 9876_04-07-2026_05-11-2026.csv   ← U.S. Bank's literal format
downloaded/2024_12_19_acct_1234.csv                    ← any prefix is fine
```

After ingest, each is moved + renamed to the canonical form:

```
downloaded/April2026_1234.csv
    → csv_sources/20260507_bofa_cc_1234_(April2026).csv
    → qfx_converted_output/20260507_bofa_cc_1234_(April2026).qfx
```

The date prefix (`20260507`) comes from the file's modification time.
Anything left over from the original name (e.g. `April2026`) becomes the
`(<note>)` postfix. Header validation also runs at this step — a file
whose contents don't match the bank's expected CSV schema is rejected
even if the filename matches.

Files that **don't** ingest are left in `downloaded/` and reported in
`logs/<timestamp>_run_errors.log`. Common reasons:

- No digit run of 4+ characters in the filename
- Digits don't match any account in `accounts.ini`
- Digits suffix-match two or more accounts (ambiguous — rename with a
  longer suffix like `_56781234` to pin it down)
- File body doesn't match the expected CSV schema for that bank
  (e.g. the bank changed their export format)

Once a file is in `csv_sources/`, it's a trusted archive — nothing in
the pipeline ever renames or modifies it. Cleanup is manual.

## `accounts.ini`

Three columns. Comma, tab, or whitespace-aligned:

```
Bank,Account Type,Account Number
Bank of America,Credit Card,4111 2222 3333 4444
USAA,Savings,9988776655
USAA,Checking,12345678
```

- Spaces / dashes / parens in `Account Number` are stripped before matching.
- Bank and Type values are case-insensitive and accept aliases (`BofA`, `cc`,
  `checking-account`, etc. — see `banks.py`).

## Filename convention

`YYYYMMDD_<bank>_<type>_<digits>[_(<note>)].csv`

| Filename | Bank | Type | Account suffix |
| --- | --- | --- | --- |
| `20260507_bofa_cc_1234.csv` | bofa | cc | last-4 |
| `20260507_usaa_sa_75678.csv` | usaa | sa | last-5 |
| `20260507_usbank_ca_9876_(current).csv` | usbank | ca | with note |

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

**Distribute:** copy `BankingCSVtoQFX.exe` + a populated `accounts.ini` +
the empty working dirs onto removable media:

```
Banking-CSV-to-QFX/
├── BankingCSVtoQFX.exe     ← double-click to launch
├── accounts.ini
├── downloaded/             ← drop bank CSV exports here
├── csv_sources/
└── qfx_converted_output/   ← QFX files for YNAB / Quicken import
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
pytest                                           # 168 tests, ~1 sec
git config --local core.hooksPath hooks          # opt-in pre-commit hook
```

Tests use synthetic data only — `tests/conftest.py` defines CSVs as Python
strings, each test runs in its own `tmp_path`. Real bank data in
`csv_sources/` and `qfx_converted_output/` is never touched.

### Adding a Bank

1. Write `parsers/<bank>.py` exposing `parse(csv_path) -> list[Transaction]`
   and `validate(csv_path) -> Optional[str]`.
2. Add a `BANKS` entry in `banks.py` with the parser, validator, ABA routing,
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
