# csv_to_qfx

Your bank stopped offering QFX downloads, but YNAB Classic / Quicken still
want QFX files. This tool converts the CSV export your bank still gives you
back into a QFX file you can import — and re-importing the same CSV won't
create duplicates, because each transaction gets a stable ID that YNAB
recognises.

## Supported banks

| Bank                          | Use this CLI key |
| ----------------------------- | ---------------- |
| Bank of America credit card   | `bofa-credit`    |
| USAA savings                  | `usaa-savings`   |
| USAA checking                 | `usaa-checking`  |

Run `python convert.py --list` for the current list. Don't see your bank?
See [Adding a new bank](#adding-a-new-bank).

## Quick start

You need Python 3.9 or later. There are no other dependencies — nothing to
`pip install`.

1. Download a CSV export from your bank's website.
2. Drop it into the matching folder under `csv_sources/`, for example:
   - `csv_sources/bofa/credit_card/`
   - `csv_sources/usaa/savings/`
   - `csv_sources/usaa/checking/`
3. Run the converter, passing your account number with `-a`:
   ```bash
   python convert.py usaa-checking csv_sources/usaa/checking/export.csv -a <your_account_number>
   ```
4. The QFX file appears in the matching folder under `qfx_converted_output/`.
5. In YNAB Classic, choose **File → Import** and pick the new `.qfx`. Done.

> Replace `<your_account_number>` with your real number. Don't put it in any
> file that you commit to git — only on the command line.

### Tip: pull the account number from the filename

Some banks include the last few digits of the account in the export filename
(for example `currentTransaction_1234.csv`). Use `-f` and the converter picks
those digits up automatically:

```bash
python convert.py bofa-credit csv_sources/bofa/credit_card/export.csv -f
```

### Tip: pass just the last 4 with `accounts.ini`

You can list your accounts in `csv_sources/accounts.ini` once and then pass
just the **last 4 digits** to `-a` (or let `-f` extract them from the
filename). The converter looks them up and writes the full account number
into the QFX.

1. Copy the template:
   ```bash
   cp csv_sources/accounts.ini.template csv_sources/accounts.ini
   ```
2. Add a row per account:
   ```
   Bank,Account Type,Account Number,Last 4 of Account Number
   Bank of America,Credit Card,4111111111111234,1234
   USAA,Savings,9988776655,
   USAA,Checking,12345678,
   ```
   (Leave `Last 4 of Account Number` blank and the converter takes the last
   four digits of `Account Number`.)
3. Use the short form on the command line:
   ```bash
   python convert.py bofa-credit csv_sources/bofa/credit_card/export.csv -a 1234
   ```

`accounts.ini` is gitignored — only the template is tracked. If two accounts
of the same type share the same last 4 (e.g. two USAA savings accounts both
ending in `5678`), pass the full account number with `-a` to disambiguate.

### All CLI options

| Flag                       | What it does                                                       |
| -------------------------- | ------------------------------------------------------------------ |
| `-a`, `--acctid <number>`  | Account number to embed in the QFX (use this **or** `-f`)          |
| `-f`, `--from-filename`    | Use trailing digits in the CSV filename as the account number      |
| `-b`, `--bankid <number>`  | Override the routing/bank ID                                       |
| `-o`, `--output <path>`    | Write the QFX somewhere other than the default mirrored folder    |
| `--org`, `--fid`           | Override the bank's FI ORG / FID values                            |
| `--list`                   | Print the list of supported banks and exit                         |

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

1. Look at the existing parsers in `parsers/` for the shape:
   - `parsers/bofa_credit.py` is the easy case — the bank gives a unique
     reference number for every transaction.
   - `parsers/usaa.py` shows what to do when the bank doesn't.
2. Add an entry to `BANKS` in `banks.py`. Set the bank's public ABA routing
   number and the FI's ORG / FID values (you can look these up at
   [ofxhome.com](https://www.ofxhome.com/)).
3. Create the matching folders, each with a `.gitkeep` placeholder so the
   structure ships with the repo:
   - `csv_sources/<bank>/<account_type>/.gitkeep`
   - `qfx_converted_output/<bank>/<account_type>/.gitkeep`

Pull requests welcome.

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
