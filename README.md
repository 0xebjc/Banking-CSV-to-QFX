# Banking CSV to QFX

[![tests](https://github.com/0xebjc/Banking-CSV-to-QFX/actions/workflows/tests.yml/badge.svg)](https://github.com/0xebjc/Banking-CSV-to-QFX/actions/workflows/tests.yml)

A small Windows app that turns the CSV files your bank lets you download
into QFX files that **YNAB Classic** (and Quicken) can import.

It exists because banks and card companies have stopped offering QFX
downloads but still offer CSV. Each transaction gets a stable ID, so
importing overlapping downloads does not create duplicates.

## Supported banks

- Bank of America — credit card
- USAA — checking, savings
- U.S. Bank — checking

## Get it

1. Download `BankingCSVtoQFX.exe` from the
   [latest release](https://github.com/0xebjc/Banking-CSV-to-QFX/releases/latest).
2. Put it in a folder of its own. Everything it uses lives next to it.

Nothing else to install — it runs on 64-bit Windows without Python. The
file is not code-signed, so Windows SmartScreen may warn the first time:
**More info → Run anyway**.

## Set up your accounts (once)

1. Double-click `BankingCSVtoQFX.exe`. On first launch it creates a
   starter `accounts.ini` next to itself.
2. Click **Edit Accounts** and add one line per account, then save:

```
Bank,Account Type,Account Number
Bank of America,Credit Card,4111 2222 3333 4444
USAA,Savings,9988776655
USAA,Checking,12345678
```

- The last 4 digits of the account number are enough.
- Spaces and dashes in the number are ignored.
- Bank and type are not case-sensitive and accept short forms
  (`BofA`, `USAA`, `USBank`, `cc`, `checking`, `savings`).

## Use it

1. Download the CSV from your bank and drop it into the app's folder.
   Leave the filename as the bank made it.
2. Click **Convert**.
3. Import the new `.qfx` file that appears in the same folder into YNAB.

### What the buttons do

| Button | What it does |
| --- | --- |
| **Convert** | Converts every CSV in the folder |
| **Edit Accounts** | Opens `accounts.ini` |
| **Open Folder** | Opens the app's folder, where new QFX files appear |
| **Open Downloads** | Opens `1_downloaded_bank_files/`, the saved bank CSVs |
| **Open Backups** | Opens `2_qfx_backup_files/`, QFX files from earlier runs |
| **Delete Downloads** | Permanently deletes the saved bank CSVs, after asking. QFX files are never deleted |
| **QUIT** | Closes the app |

### What happens when you click Convert

1. Every CSV in the folder is checked first. If **any** file has a
   problem, the problems are listed and **nothing is changed** — fix or
   remove that file and click Convert again.
2. QFX files left from the previous run move into
   `2_qfx_backup_files/`, one subfolder per account.
3. The new QFX files appear in the app's folder.
4. Each converted CSV moves into `1_downloaded_bank_files/`.

```
your folder/
├── BankingCSVtoQFX.exe
├── accounts.ini
├── <drop bank CSVs here>       ← new .qfx files appear here too
├── 1_downloaded_bank_files/    ← the bank CSVs you converted
└── 2_qfx_backup_files/         ← QFX files from earlier runs
    └── bofa_cc_1234/           ← one subfolder per account
```

### How files are named

Every file the app keeps is named date first, then the account, then the
bank's original filename in parentheses, untouched:

`YYYYMMDD - <bank>_<type>_<last4>_(<original filename>).qfx`

For example `April2026_1234.csv` becomes
`20260507 - bofa_cc_1234_(April2026_1234).qfx`, and the saved CSV gets
the same name with `.csv`. The date is the day the file was downloaded.
If a name is already taken, `_1`, `_2`, … is added.

### How a file is matched to an account

The app looks for digits in the filename that match the end of one
account number in `accounts.ini` (4 or more digits), then checks that the
file's contents look like that bank's format. Typical bank filenames work
as they are:

```
April2026_1234.csv
currentTransaction_1234.csv
bk_download_9988776655.csv
Checking - 9876_04-07-2026_05-11-2026.csv
```

A file with no digits in its name still works if its contents match
exactly one of your accounts.

### If a file will not convert

The log names the file and the reason. Common ones:

- The filename has no account digits, or they match none of your accounts.
- The digits match two accounts — rename the file with more digits.
- The contents do not match the bank's usual format (the bank may have
  changed its export).
- A row has a date or amount the app cannot read. It stops rather than
  silently leaving a transaction out.
- `accounts.ini` has a mistake: a misspelled bank, an unknown account
  type, a number shorter than 4 digits, or the same number on two lines.

Transactions the bank marks as pending are skipped and listed in the
log; they come through in a later download once they post.

## When a card or account number changes

If the bank reissues a card (fraud, theft) while you still have downloads
that overlap the changeover, put the old number in a fourth column
instead of adding a new line:

```
Bank,Account Type,Account Number,Previous Account Number
Bank of America,Credit Card,5000 6666 7777 8888,4111 2222 3333 4444
```

Files named with either number then match, and the QFX keeps the old
number as its account ID so YNAB still recognises transactions it has
already imported. Once your downloads no longer overlap the changeover,
you can remove the old number again.

## Privacy

Everything stays on your computer. The app does not connect to the
internet, and nothing it reads or writes leaves its folder.

## More

- [Running from source, the command line, and building the .exe](docs/DEVELOPMENT.md)

QFX is Intuit's variant of the open [OFX](https://www.ofx.net/) format;
this tool writes it from the public specification. It is not affiliated
with any bank, with Intuit, or with YNAB.

## License

MIT — see [LICENSE](LICENSE).
