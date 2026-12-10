# Development, command line, and building

The [main README](../README.md) covers using the released Windows app.
This page is for running from source, the command line, building the
`.exe`, and changing the code.

## Run from source

Needs Python 3.10+ (any OS). No runtime dependencies.

```bash
git clone https://github.com/0xebjc/Banking-CSV-to-QFX.git
cd Banking-CSV-to-QFX
cp src/accounts.ini.template accounts.ini   # then edit with your accounts
```

`accounts.ini` is gitignored.

`src/` is the whole app — copy its contents wherever the app should live
(thumb drive, another PC; no `.git`, `wheels/`, or tests needed) and run
it from that folder:

```bash
python convert.py            # convert every CSV in the folder (same as the Convert button)
python app.py                # the GUI
python convert.py --rebuild  # regenerate every QFX from 1_downloaded_bank_files/
python convert.py -f path/to/file.csv   # one file anywhere; QFX is written next to it
python convert.py --list     # list supported banks
```

`-f` needs a canonically named file,
`YYYYMMDD - <bank>_<type>_<digits>[_(<note>)].csv`
(the older `YYYYMMDD_<bank>_<type>_<digits>[_(<note>)].csv` is still read).

## How a run works

1. `accounts.ini` is validated; any mistake stops the run.
2. Every dropped `.csv` is matched to an account, validated against the
   bank's header schema, parsed and rendered to QFX **in memory**.
3. If any file failed, every problem is printed and written to
   `logs/<timestamp>_run_errors.log`, and nothing on disk changes.
4. Otherwise previous QFX files are moved to
   `2_qfx_backup_files/<bank>_<type>_<last4>/`, each new QFX is written,
   and only then is its source CSV moved to `1_downloaded_bank_files/`.

Notes:

- Matching takes every run of 4+ digits in the filename and looks for one
  that equals, or is a right-aligned suffix of, exactly one account
  number. Digit-less names fall back to matching the file body against
  each account's bank schema.
- The date prefix is the file's modification time.
- Conversion is deterministic: the same CSV always gives the same
  `<FITID>` values, which is what makes YNAB de-duplicate and what makes
  `--rebuild` safe.
- With a `Previous Account Number` set, the QFX `ACCTID` is the previous
  number (YNAB scopes duplicate detection to that id).
- Files and folders from older versions are migrated automatically:
  `downloaded/`, `csv_sources/`, `qfx_converted_output/`, and old-style
  filenames.

## Tests

```bash
pip install -r requirements-dev.txt
pytest
git config --local core.hooksPath hooks          # opt-in pre-commit hook
```

Tests use synthetic data only — `tests/conftest.py` defines CSVs as
Python strings and each test runs in its own `tmp_path`. Real bank data
in your working copy is never touched. CI runs them on Python 3.10–3.13.

## Adding a bank

1. Write `src/parsers/<bank>.py` exposing `parse(csv_path) -> list[Transaction]`
   and `validate(csv_path) -> Optional[str]`. Pending rows are skipped via
   `report_pending`; unreadable rows must fail the file via
   `raise_if_bad_rows` (both in `src/ofx.py`).
2. Add a `BANKS` entry in `src/banks.py` with the parser, validator, ABA
   routing, FI ORG/FID (look up at [ofxhome.com](https://www.ofxhome.com/)),
   and a `bank_token` (e.g. `chase`, `wells`).
3. Add the bank to `BANK_ALIASES` so users can write `Chase` / `chase` /
   `JPMC` interchangeably in `accounts.ini`.

## Building the Windows .exe

`app.py` is a tkinter GUI bundled into a single self-contained `.exe`
with PyInstaller; the `.exe` carries its own Python interpreter.

### Via GitHub Actions (how releases are made)

`.github/workflows/build-exe.yml` runs the tests and then PyInstaller on
a hosted Windows runner. Trigger it from the Actions tab (the `.exe` is
uploaded as a workflow artifact) or push a `v*` tag (the `.exe` is also
attached to a GitHub Release):

```bash
git tag v1.2.3 && git push --tags
```

### Locally, offline, on Windows

Install 64-bit Python 3.11 or newer from
[python.org/downloads](https://www.python.org/downloads/) with **"Add
python.exe to PATH"** checked. The installer also registers the `py`
launcher, which `build.bat` uses to pick the newest Python. Silent
equivalent:

```cmd
python-3.X.Y-amd64.exe /quiet InstallAllUsers=0 PrependPath=1 Include_test=0
```

Then:

```cmd
cd Banking-CSV-to-QFX
build.bat       :: builds dist\BankingCSVtoQFX.exe (offline)
run.bat         :: alternative — launches the GUI from source (no build)
```

`build.bat` runs `python -m ensurepip`, installs build dependencies from
`wheels/` (offline — all transitives vendored), then runs PyInstaller.

### Refreshing the vendored wheels

On a machine with internet:

```bash
bash refresh_wheels.sh && git add wheels/ && git commit -m "Refresh wheels"
```

## Keeping account data out of git

`.gitignore` blocks `*.csv`, `*.qfx`, `*.ofx`, `accounts.*`, and
`secrets.*` everywhere, so account numbers never enter version control.
If one is committed by accident, rotate it and scrub history with
`git filter-repo`.
