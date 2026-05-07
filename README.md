# csv_to_qfx

[![tests](https://github.com/0xebjc/Banking-CSV-to-QFX/actions/workflows/tests.yml/badge.svg)](https://github.com/0xebjc/Banking-CSV-to-QFX/actions/workflows/tests.yml)

Your bank stopped offering QFX downloads, but YNAB Classic / Quicken still
want QFX files. This tool converts the CSV export your bank still gives you
back into a QFX file you can import — and re-importing the same CSV won't
create duplicates, because each transaction gets a stable ID that YNAB
recognises.

## Supported banks

| Bank                          | `accounts.ini` Bank | `accounts.ini` Account Type |
| ----------------------------- | ------------------- | --------------------------- |
| Bank of America credit card   | `Bank of America`   | `Credit Card`               |
| USAA savings                  | `USAA`              | `Savings`                   |
| USAA checking                 | `USAA`              | `Checking`                  |

Run `python convert.py --list` for the up-to-date list. Don't see your bank?
See [Adding a new bank](#adding-a-new-bank).

## Quick start

You need Python 3.9 or later. There are no other dependencies — nothing to
`pip install`.

1. **Set up `accounts.ini` once:**
   ```bash
   cp accounts.ini.template accounts.ini
   ```
   Add one row per account — three columns, that's it:
   ```
   Bank,Account Type,Account Number
   Bank of America,Credit Card,4111111111111234
   USAA,Savings,9988776655
   USAA,Checking,12345678
   ```
   `accounts.ini` is gitignored — never committed. The format is
   auto-detected: commas, tabs, or whitespace-aligned columns all work
   (see "Account file formats" below).

2. **Drop your bank CSV exports** somewhere — two paths:

   **Easiest: drop them in `downloaded/`** with whatever filename your
   bank used (`April2026_1234.csv`, `bk_download_9988776655.csv`, etc.).
   On the next `python convert.py` run, each file gets matched to the
   right account in `accounts.ini` by the digits in its filename, then
   moved into the canonical `csv_sources/<bank>/` location with a
   tidy filename:
   ```
   downloaded/April2026_1234.csv
       → csv_sources/bofa/20260507_cc_1234_(April2026).csv
   ```
   The date prefix comes from the file's modification time. Anything
   left over from the original filename (e.g. `April2026`, `bk_download`)
   is preserved as a `(<note>)` postfix. Files that don't match any
   account in `accounts.ini` stay in `downloaded/` and are reported in
   the run-error log.

   **Or, drop them directly into the bank folder** with the canonical
   filename, skipping ingest:
   - `csv_sources/bofa/20260507_cc_1234.csv`        (credit card)
   - `csv_sources/usaa/20260507_ca_4567.csv`        (checking)
   - `csv_sources/usaa/20260507_sa_5678.csv`        (savings)

3. **Convert.** Two modes:
   ```bash
   # batch — convert every CSV under csv_sources/, mirrored to qfx_converted_output/
   python convert.py

   # one specific file anywhere — output written next to the input
   python convert.py -f path/to/20260507_cc_1234.csv
   ```

4. **Import the resulting `.qfx` into YNAB Classic** (File → Import) or
   Quicken. Re-importing the same CSV later will not duplicate transactions
   — each one gets a stable ID that YNAB recognises.

### How account matching works

The trailing digit run in a CSV filename is matched dynamically against
the `Account Number` column in `accounts.ini`:

- **Full equality** always counts.
- **Right-aligned suffix** at length **4 or more** counts. If your account
  is `99988875678`, then `5678` (4), `75678` (5), `875678` (6), and so on
  through the full number all resolve to it.
- Anything **shorter than 4 digits** is rejected unless it exactly equals
  the whole Account Number (only relevant for accounts that are themselves
  3 digits or fewer).
- **No middle/left match** — `1234` will never match `1234567890` because
  `1234` is at the left, not the right.

There's no `Last 4` column, no `shortcut_length` directive, no per-row
override — the program computes the suffix at lookup time.

### What happens when a suffix collides

If two accounts both end in `5678` and a file is named `..._5678.csv`,
the tool can't tell which account the file belongs to and the file is
logged as a skip. Rename it with a longer suffix
(e.g. `..._15678.csv` or `..._25678.csv`) and it'll resolve uniquely on
the next run. No file edits to `accounts.ini`, no special handling.

### Account file formats

`accounts.ini` is auto-parsed in whichever format is convenient — the
delimiter is detected from the header line:

| Header contains | Mode               | Multi-word values         |
| --------------- | ------------------ | ------------------------- |
| `,`             | Comma-separated    | Quote them: `"Bank of America"` |
| Tab character   | Tab-separated      | Tabs are the only delimiter |
| Neither         | Whitespace-aligned | Separated by **2+ spaces**; quote multi-word values: `"Bank of America"` |

Pick whichever your editor produces. Sublime Text and friends often
convert tabs to multiple spaces — that's the whitespace-aligned mode.

### Aliases and forgiving formatting

Two more conveniences in `accounts.ini`:

- **Bank and Account Type are case-insensitive and accept aliases**
  (defined in `banks.py` → `BANK_ALIASES` and `ACCOUNT_TYPE_ALIASES`).
  All of these resolve to the same canonical row:

  | You can write…                       | Resolves to        |
  | ------------------------------------ | ------------------ |
  | `BofA`, `BoA`, `BAC`, `bank-of-america` | `Bank of America` |
  | `USAA FSB`, `usaa`                   | `USAA`             |
  | `cc`, `credit-card`, `creditcard`    | `Credit Card`      |
  | `ca`, `checking-account`, `chk`      | `Checking`         |
  | `sa`, `savings-account`, `sav`       | `Savings`          |

- **Account Number accepts non-digit separators** for readability —
  spaces, dashes, parens are all stripped before matching:

  ```
  Bank        Account Type        Account Number
  BofA        Credit Card         4111 2222 3333 4444
  USAA        Checking            123-456-7890
  ```

  Filenames remain digits-only (`20260507_cc_4444.csv`) — the leniency
  applies only to the `Account Number` column in the ini.

### Filename convention

`YYYYMMDD_<type-token>_<digits>[_(<note>)].csv`

- The 8-digit date prefix is **required** — every filename starts with
  `YYYYMMDD_`.
- The type token and digit run are **required**.
- The `_(<note>)` postfix is **optional** and lets you annotate which
  export window the file represents — useful when a bank lets you
  download multiple overlapping statements (current / last 30 / 30-60
  days back / etc.). Any text other than `)` is allowed inside the
  parens. The note is preserved through to the output `.qfx` filename
  but doesn't affect account matching.

Examples:

| Filename                                       | Type | Digits  | Note            |
| ---------------------------------------------- | ---- | ------- | --------------- |
| `20260507_cc_1234.csv`                         | `cc` | `1234`  | —               |
| `20260507_credit-card_1234.csv`                | `credit-card` | `1234` | — (canonical token) |
| `20260507_ca_4567.csv`                         | `ca` | `4567`  | —               |
| `20260507_sa_75678.csv`                        | `sa` | `75678` | — (5-digit shortcut) |
| `20260507_cc_4111222233334444.csv`             | `cc` | full    | —               |
| `20260507_cc_1234_(current).csv`               | `cc` | `1234`  | `current`       |
| `20260407_cc_1234_(last-30-days).csv`          | `cc` | `1234`  | `last-30-days`  |
| `20260307_cc_1234_(30-60-days-back).csv`       | `cc` | `1234`  | `30-60-days-back` |

**Type tokens** are defined in `banks.py` → `ACCOUNT_TYPE_ALIASES`:

| Tokens                                        | Canonical type   |
| --------------------------------------------- | ---------------- |
| `ca`, `chk`, `checking`, `checking-account`   | Checking         |
| `sa`, `sav`, `savings`, `savings-account`     | Savings          |
| `cc`, `credit-card`, `creditcard`             | Credit Card      |
| `mm`, `money-market`                          | Money Market     |
| `cl`, `credit-line`                           | Credit Line      |
| `cd`                                          | CD               |
| `ln`, `loan`                                  | Loan             |
| `mtg`, `mortgage`                             | Mortgage         |
| `inv`, `investment`                           | Investment       |
| `ira`, `hsa`, `401k`                          | IRA / HSA / 401(k) |

Add aliases there when you onboard a new account type.

**Rules the converter enforces:**

- The trailing digits are **right-aligned** with an account — they must
  equal a row's full Account Number or its shortcut value exactly. A digit
  run that appears in the middle or start of an account number is never a
  match.
- Both the **type token** and the **digit run** are required. Files like
  `20260507.csv`, `bk_download.csv`, or `currentTransaction_1234.csv` (no
  type token) are rejected.
- In **batch** mode, the bank inferred from the filename's type token must
  match the bank inferred from the file's directory. If you drop a credit
  card export into `csv_sources/usaa/`, you'll get a clear error pointing
  at the right directory.

### Bad files don't stop a run

Batch mode is **continue-on-error**. Any CSV that can't be matched is
logged to `logs/<timestamp>_run_errors.log` (gitignored) and skipped,
while everything else still converts. At the end you'll see:

```
N file(s) did not convert (naming incorrect or account lookup had no match)
— see logs/20260507_152233_run_errors.log
```

`-f` (single-file) mode is fail-fast — there's only one file to report.

### What the converter rejects, and why

The validation is strict by design. Every file that gets converted must be
traceable to exactly one row in `accounts.ini`:

| Situation | Result |
| --- | --- |
| Filename has no trailing digits | Error — rename to `…_<last4>.csv` |
| Digits don't match any row in `accounts.ini` | Error — add the account or fix the filename |
| Digits match an account, but the file is in the wrong folder | Error — message names the correct folder, suggesting the file was misfiled |
| Digits match multiple last-4s in `accounts.ini` (collision) | Error — pass the full Account Number to disambiguate |

The "wrong folder" check is the most useful one in practice: if you drop
`20260506_1234.csv` into `csv_sources/usaa/savings/` but `1234` actually
belongs to your Bank of America credit card, the converter says so and tells
you which folder to move the file into.

### CLI options

| Flag                        | What it does                                                                            |
| --------------------------- | --------------------------------------------------------------------------------------- |
| (no args)                   | Batch: walk every `csv_sources/<bank>/`, write mirrored output under `qfx_converted_output/` |
| `-f`, `--file <path>`       | One specific CSV anywhere; output written next to input                                 |
| `-o`, `--output <path>`     | Explicit output `.qfx` path (single-file mode only)                                     |
| `--list`                    | Print the list of supported banks and exit                                              |

Batch mode is **continue-on-error** — bad files are logged to
`logs/YYYYMMDD_HHMMSS_run_errors.log` and skipped, while everything else
still converts. `-f` is fail-fast (single file, single error to report).

## Pick an account number and keep it consistent

YNAB and Quicken identify "the same account on a later import" by the
combination of bank ID + account number. The actual digits don't have to
match what your bank used historically — but they **do** have to be the same
on every run, otherwise YNAB will think each import is a brand-new account
and ask you to link it again.

Pick a number once (your real account number is the obvious choice) and use
the same value forever.

## How duplicate detection works

When YNAB imports a QFX, it skips any transaction whose ID it has already
seen. Every transaction this tool produces gets a stable ID:

- **Bank of America** includes a unique reference number for each
  transaction. The tool uses that directly.
- **USAA** doesn't include a reference number, so the tool builds an ID from
  the date, amount, and original description. Re-running on the same CSV
  produces the same IDs, and YNAB de-duplicates correctly.

Pending transactions (BofA `TEMPRET` rows, USAA `Pending` status) are skipped
on purpose. Re-export and re-import them once they post at the bank.

## Privacy

This is a tool for your own financial data. Two safety nets are baked in:

1. **`.gitignore`** blocks all `*.csv`, `*.qfx`, and `*.ofx` files anywhere
   in the repo, plus anything named `accounts.*` or `secrets.*`. Your
   exports and generated QFX files will never be tracked by git.
2. **Account numbers stay on the command line.** Public bank info (routing
   numbers, FI ORG/FID values) lives in `banks.py`, but anything specific to
   your account is provided each time you run the converter — never stored.

If you accidentally commit a real account number, rotate the account and
scrub history with `git filter-repo` (or BFG). A plain force-push isn't
enough — anyone who already cloned the repo still has the data.

## Adding a new bank

If your bank isn't listed, you can add it. You'll need a sample CSV export
and some comfort with Python.

### 1. Write a parser

Create `parsers/<your_bank>_<type>.py` that exposes
`parse(csv_path: Path) -> list[Transaction]`. Two reference shapes:

- `parsers/bofa_credit.py` — the bank's CSV includes a unique reference
  number per transaction; use it directly as `FITID`.
- `parsers/usaa.py` — no reference number; build a stable `FITID` from
  date + amount + description, with a `#N` suffix for same-day duplicates.

> **Don't share parsers across account types of the same bank without
> verifying.** Different account types from one bank may export different
> CSV schemas. The default assumption when adding a new account type is
> "write a new parser file"; only point at an existing parser after you've
> manually compared a real export against the existing parser's expected
> shape. (`parsers/usaa.py` happens to be shared between USAA Savings and
> Checking because the schemas are byte-for-byte identical — that's
> documented in the file's docstring.)

Skip Pending / non-posted rows. Map bank-specific signs/category strings to
`TRNTYPE` values (`INT`, `DIV`, `XFER`, `FEE`, `ATM`, `CHECK`, `DEP`,
`DIRECTDEP`, otherwise `CREDIT`/`DEBIT` based on amount sign).

### 2. Register the bank

Add an entry to the `BANKS` dict in `banks.py`:

```python
"yourbank-savings": Bank(
    display_name="YourBank savings",
    parser=yourbank.parse,
    defaults=AccountInfo(
        acct_type="BANK",                     # or "CREDITCARD"
        acct_id="",                           # filled at runtime
        bank_id="123456789",                  # ABA routing number (public)
        bank_acct_type="SAVINGS",             # CHECKING|SAVINGS|MONEYMRKT|CREDITLINE
        org="Your Bank, N.A.",                # FI ORG (look up at ofxhome.com)
        fid="0000",                           # FI FID
        intu_bid="0000",                      # INTU.BID (Quicken hint)
    ),
    csv_dir="yourbank",                       # bank-level dir under csv_sources/ + qfx_converted_output/
    bank_label="YourBank",                    # must match accounts.ini "Bank" column
    account_type_label="Savings",             # must match accounts.ini "Account Type" column
),
```

If your account type isn't already in `ACCOUNT_TYPE_ALIASES` (also in
`banks.py`), add a token alias for it there so users can refer to it in
filenames as `<prefix>_<token>_<digits>.csv`.

The two `*_label` fields are how the converter maps an `accounts.ini` row
back to a parser. Anything in `accounts.ini` whose `Bank` and
`Account Type` columns match these labels (case-insensitive) will use this
bank's parser.

### 3. Add the folders

If the bank's directory doesn't already exist (e.g., you're adding the
first account type for a brand-new bank):

```bash
mkdir -p csv_sources/yourbank qfx_converted_output/yourbank
touch    csv_sources/yourbank/.gitkeep qfx_converted_output/yourbank/.gitkeep
```

The `.gitkeep` placeholders ensure the directory structure ships with the
repo even though `*.csv`/`*.qfx` are gitignored. Adding additional account
types for an existing bank doesn't require any new directories.

### 4. Add a row to your local `accounts.ini`

```
YourBank,Savings,1234567890,
```

(Last 4 left blank; the converter takes the last four digits of the Account
Number automatically.)

### 5. Smoke test

Drop a sample export into `csv_sources/yourbank/` named
`<prefix>_<type-token>_<digits>.csv`, e.g. `20260507_sa_7890.csv`, then run:

```bash
python convert.py
```

Pull requests welcome — please scrub real account numbers from any
samples or docs before submitting.

## Running the tests

The test suite uses pytest. Production code stays stdlib-only; pytest is
the only dev-time dep.

```bash
pip install -r requirements-dev.txt
pytest
```

Tests live under `tests/` and are fully self-contained — synthetic CSV and
`accounts.ini` content lives as Python strings in `tests/conftest.py`, and
each test gets a fresh isolated `tmp_path` workspace, so nothing on disk is
mutated and no real bank data is needed.

### Optional: pre-commit hook

A tracked pre-commit hook in `hooks/pre-commit` runs the full test suite
before every commit, aborting the commit if anything fails. Enable it
once per clone:

```bash
git config --local core.hooksPath hooks
```

The hook is opt-in — without that one-time `git config`, your commits
behave normally. To bypass for a single commit (e.g. work-in-progress):

```bash
git commit --no-verify ...
```

## About the format

[OFX (Open Financial Exchange)](https://www.ofx.net/) is a public specification
for exchanging financial data between institutions and software. **QFX** is
Intuit's flavor of OFX 1.0.2 — it's the same SGML format with two optional
extra tags (`INTU.BID`, `INTU.USERID`).

This tool writes QFX text from scratch using the public OFX spec. It does not
copy, redistribute, or include any Intuit code, libraries, or specification
text. Its purpose is interoperability: letting you keep importing your own
bank's transactions into software you already own (YNAB Classic / Quicken)
after your bank stopped offering direct QFX downloads.

## Disclaimer

Unaffiliated with any bank, with Intuit, with Quicken, or with YNAB. Always
check the imported transactions against your bank statement before relying on
the result. MIT licensed — see [LICENSE](LICENSE).
