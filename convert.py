#!/usr/bin/env python3
"""CLI: convert bank CSV exports to QFX for YNAB / Quicken import.

Filename convention:  YYYYMMDD_<bank>_<type>_<digits>[_(<note>)].csv

  20260507_bofa_cc_1234.csv               # BofA Credit Card, last-4
  20260507_bofa_credit-card_1234.csv      # same, canonical type token
  20260507_usaa_ca_4567.csv               # USAA Checking
  20260507_usaa_sa_75678.csv              # USAA Savings, 5-digit suffix
  20260507_usbank_ca_9876_(current).csv   # postfix annotation preserved
  20260507_bofa_cc_1234_(30-60-days-back).csv

Bank tokens (`bofa`, `usaa`, `usbank`) and type tokens (`cc`, `ca`,
`sa`, etc.) live in `banks.py` → BANK_ALIASES / ACCOUNT_TYPE_ALIASES.
Both csv_sources/ and qfx_converted_output/ are flat directories — no
per-bank subfolders.

Account matching is right-aligned: the trailing digits in the filename
must equal a full Account Number, or be a 4+-digit suffix of one. Middle
and left-aligned matches are never accepted.

Modes:

  1. Batch (no args)
       python convert.py
     Walks every csv_sources/*.csv. Bad files are logged to
     logs/<timestamp>_run_errors.log and skipped; good files convert.

  2. Single file
       python convert.py -f <path/to/file.csv>
     Convert one CSV anywhere on disk. Output goes NEXT TO the input.
     Fail-fast (single error to report).
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import List, Optional, Tuple

from accounts import (
    DEFAULT_PATH as ACCOUNTS_PATH,
    bank_key_for,
    find_matching_rows,
    load_accounts,
)
from banks import (
    BANKS,
    Bank,
    known_account_type_tokens,
    resolve_account_type,
    resolve_bank,
)
from intake import ingest_downloaded
from ofx import write_qfx

CSV_SOURCES = Path("csv_sources")
OUTPUT_ROOT = Path("qfx_converted_output")
LOG_DIR = Path("logs")


class ResolutionError(Exception):
    """A single CSV could not be matched to an accounts.ini row.

    Multi-file modes (batch, `-a`) catch these per-file, accumulate them,
    and write a run log at the end. Single-file mode (`-f`) re-raises as
    SystemExit so the user gets a fail-fast error.
    """


def _list_csv_files(directory: Path) -> List[Path]:
    """Case-insensitive .csv listing — picks up `.csv`, `.CSV`, `.Csv`, etc."""
    if not directory.is_dir():
        return []
    return sorted(
        p for p in directory.iterdir()
        if p.is_file() and p.suffix.lower() == ".csv"
    )


def _list_banks() -> None:
    print("Supported banks:")
    width = max(len(k) for k in BANKS)
    for key, bank in sorted(BANKS.items()):
        print(f"  {key:<{width}}  {bank.display_name}  (token: {bank.bank_token})")


# Filename: YYYYMMDD_<bank-token>_<type-token>_<digits>[_(<note>)].csv
#
# Strict format:
#   - MUST start with an 8-digit date (YYYYMMDD)
#   - Then _<bank-token>_<type-token>_<digits>
#   - Optional _(<note>) postfix annotating the export window
#     (e.g. "current", "last-30-days", "30-60-days-back"). Any text other
#     than `)` is allowed inside the parens. The note is preserved
#     through to the output .qfx filename but does not affect matching.
# Used with re.fullmatch so any extra text rejects the filename.
_FILENAME_RE = re.compile(
    r"\d{8}_([a-zA-Z][a-zA-Z0-9-]*)_([a-zA-Z][a-zA-Z0-9-]*)_(\d{2,})(?:_\([^)]*\))?"
)


def _parse_filename(
    name: str,
) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """Return (bank_token, account_type_token, digits) or (None, None, None)
    on no match. The filename stem must fully match
    YYYYMMDD_<bank>_<type>_<digits>[_(<note>)]."""
    m = _FILENAME_RE.fullmatch(Path(name).stem)
    if m:
        return m.group(1), m.group(2), m.group(3)
    return None, None, None


def _output_path_for(input_csv: Path) -> Path:
    """csv_sources/foo.csv → qfx_converted_output/foo.qfx.
    Paths outside csv_sources/ get their .qfx written next to the input."""
    parts = input_csv.parts
    if CSV_SOURCES.name in parts:
        out_parts = tuple(
            OUTPUT_ROOT.name if p == CSV_SOURCES.name else p for p in parts
        )
        return Path(*out_parts).with_suffix(".qfx")
    return input_csv.with_suffix(".qfx")


def _convert_one(
    csv_path: Path, bank: Bank, acct_id: str, output: Optional[Path] = None
) -> int:
    txns = bank.parser(csv_path)
    if not txns:
        raise ResolutionError(f"parser produced no transactions from {csv_path}")
    account = replace(bank.defaults, acct_id=acct_id)
    out = output if output is not None else _output_path_for(csv_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    qfx = write_qfx(account, txns)
    out.write_text(qfx, encoding="ascii", newline="")
    print(f"  {csv_path}  →  {out}  ({len(txns)} txns)")
    return len(txns)


def _resolve_via_filename(csv_path: Path, rows: List[dict]) -> Tuple[str, str]:
    """Filename → (full_account_number, bank_key) via accounts.ini.

    Raises ResolutionError on any per-file resolution failure so callers
    can decide whether to abort or accumulate.
    """
    bank_tok, type_tok, digits = _parse_filename(csv_path.name)
    if not bank_tok or not type_tok or not digits:
        raise ResolutionError(
            f"filename does not match "
            f"YYYYMMDD_<bank>_<type>_<digits>[_(<note>)].csv "
            f"(e.g. 20260507_bofa_cc_1234.csv) — the 8-digit date, bank "
            f"token, type token, and digits are all required"
        )

    canonical_bank = resolve_bank(bank_tok)
    if canonical_bank is None:
        raise ResolutionError(
            f"filename bank token '{bank_tok}' is not a known bank "
            f"(see BANK_ALIASES in banks.py)"
        )

    canonical_type = resolve_account_type(type_tok)
    if canonical_type is None:
        valid = ", ".join(known_account_type_tokens())
        raise ResolutionError(
            f"filename type token '{type_tok}' is not a known account "
            f"type. Allowed: {valid}"
        )

    by_bt = [
        r for r in rows
        if r.get("bank", "").strip().lower() == canonical_bank.lower()
        and r.get("account_type", "").strip().lower() == canonical_type.lower()
    ]
    if not by_bt:
        raise ResolutionError(
            f"filename says this is a {canonical_bank} {canonical_type} "
            f"account, but accounts.ini has no matching row"
        )

    matches = find_matching_rows(digits, by_bt)
    if len(matches) == 1:
        row = matches[0]
    elif len(matches) > 1:
        nums = ", ".join(r["account_number"] for r in matches)
        raise ResolutionError(
            f"digits '{digits}' match multiple {canonical_bank} "
            f"{canonical_type} accounts ({nums}). Rename with a longer "
            f"suffix or the full Account Number"
        )
    else:
        # Helpful hint: do those digits match an account at a DIFFERENT
        # bank/type? If so, the filename token is probably wrong.
        other = find_matching_rows(digits, rows)
        if other:
            first = other[0]
            raise ResolutionError(
                f"no {canonical_bank} {canonical_type} account with digits "
                f"'{digits}' in accounts.ini, but those digits match a "
                f"{first.get('bank')} {first.get('account_type')} account "
                f"({first['account_number']}) — check the filename's bank "
                f"or type token"
            )
        raise ResolutionError(
            f"no {canonical_bank} {canonical_type} account with digits "
            f"'{digits}' in accounts.ini — add the account or rename the file"
        )

    bank_key = bank_key_for(row, BANKS)
    if bank_key is None:
        raise ResolutionError(
            f"accounts.ini row matched ({row['account_number']}) but no parser "
            f"is registered for Bank='{row.get('bank')}' "
            f"Account Type='{row.get('account_type')}' in banks.py"
        )
    return row["account_number"], bank_key


def _write_error_log(errors: List[Tuple[Path, str]]) -> Optional[Path]:
    """Write logs/<timestamp>_run_errors.log. Returns the path or None if
    there were no errors to log."""
    if not errors:
        return None
    LOG_DIR.mkdir(exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    log_path = LOG_DIR / f"{ts}_run_errors.log"
    with log_path.open("w", encoding="utf-8") as f:
        f.write(f"csv_to_qfx run errors — {ts}\n")
        f.write(f"{len(errors)} file(s) did not convert\n")
        f.write("=" * 70 + "\n\n")
        for path, reason in errors:
            f.write(f"{path}\n  {reason}\n\n")
    return log_path


def _purge_old_logs(today_yyyymmdd: str) -> int:
    """Delete logs/*_run_errors.log files whose YYYYMMDD prefix doesn't
    match today's date. Run at the start of each batch so the logs/
    directory only ever holds entries from the current day's runs.
    Returns the count of files deleted."""
    if not LOG_DIR.is_dir():
        return 0
    deleted = 0
    today_prefix = f"{today_yyyymmdd}_"
    for log in LOG_DIR.glob("*_run_errors.log"):
        if not log.name.startswith(today_prefix):
            try:
                log.unlink()
                deleted += 1
            except OSError:
                pass
    return deleted


def _print_summary(errors: List[Tuple[Path, str]], log_path: Optional[Path]) -> None:
    if not errors:
        return
    n = len(errors)
    plural = "s" if n != 1 else ""
    sys.stdout.flush()  # let the conversion lines + Done: print first
    print(
        f"\n{n} file{plural} did not convert "
        f"(naming incorrect or account lookup had no match) — "
        f"see {log_path}"
    )


def _run_batch(rows: List[dict], output_override: Optional[Path]) -> int:
    """Walk csv_sources/*.csv (flat). Per-file errors are logged and the
    file is skipped; good files still convert.

    Before converting, runs ingest_downloaded() to move and rename any
    new CSVs the user has dropped into ./downloaded/. Ingest errors are
    merged into the run's error log alongside any conversion failures.
    """
    if not CSV_SOURCES.is_dir():
        print(f"no {CSV_SOURCES}/ directory present", file=sys.stderr)
        return 2

    # Sweep stale log files from previous days at the start of every
    # batch. Same-day runs accumulate; the first run of a new day clears
    # everything older first.
    purged = _purge_old_logs(datetime.now().strftime("%Y%m%d"))
    if purged:
        print(f"Cleared {purged} log file(s) from previous days")

    moved, ingest_errors = ingest_downloaded(rows)
    if moved:
        print(f"Ingested {moved} file(s) from downloaded/")

    all_errors: List[Tuple[Path, str]] = list(ingest_errors)
    converted = 0
    txn_total = 0

    for csv_path in _list_csv_files(CSV_SOURCES):
        try:
            full_acct, bank_key = _resolve_via_filename(csv_path, rows)
        except ResolutionError as e:
            all_errors.append((csv_path, str(e)))
            continue
        bank = BANKS[bank_key]
        try:
            n = _convert_one(csv_path, bank, full_acct, output_override)
            converted += 1
            txn_total += n
        except ResolutionError as e:
            all_errors.append((csv_path, str(e)))
        except Exception as e:
            all_errors.append((csv_path, f"parser/writer failed: {e}"))

    print(f"\nDone: {converted} file(s) converted, {txn_total} transactions.")
    log_path = _write_error_log(all_errors)
    _print_summary(all_errors, log_path)
    return 1 if all_errors else 0


def _run_single_file(
    file_path: Path, rows: List[dict], output_override: Optional[Path]
) -> int:
    """`-f PATH` mode. Single-file = fail-fast: any resolution error is
    raised as SystemExit instead of being logged. Files passed via -f
    bypass ingest, so format validation runs here as a safety net."""
    if not file_path.is_file():
        raise SystemExit(f"file not found: {file_path}")
    try:
        full_acct, bank_key = _resolve_via_filename(file_path, rows)
    except ResolutionError as e:
        raise SystemExit(f"{file_path}: {e}")
    bank = BANKS[bank_key]
    if bank.validator:
        err = bank.validator(file_path)
        if err:
            raise SystemExit(
                f"{file_path}: format validation failed for "
                f"{bank.bank_label} {bank.account_type_label}: {err}"
            )
    out = output_override if output_override is not None else file_path.with_suffix(".qfx")
    print(f"-f: {bank.display_name} (acct {full_acct})")
    try:
        _convert_one(file_path, bank, full_acct, out)
    except ResolutionError as e:
        raise SystemExit(f"{file_path}: {e}")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)

    if "--list" in argv:
        _list_banks()
        return 0

    p = argparse.ArgumentParser(
        prog="convert.py",
        description=(
            "Convert bank CSV exports to QFX. With no arguments, walks all of "
            "csv_sources/ and writes mirrored output under qfx_converted_output/. "
            "Bad files are logged to logs/<timestamp>_run_errors.log and skipped."
        ),
    )
    p.add_argument(
        "-f", "--file", metavar="PATH", type=Path,
        help="path to a single CSV. Account type and number are inferred from "
             "the filename via accounts.ini. Output written next to input.",
    )
    p.add_argument(
        "-o", "--output", type=Path,
        help="explicit output path (single-file mode only).",
    )
    p.add_argument(
        "--list", action="store_true", help="list supported banks and exit",
    )
    args = p.parse_args(argv)

    rows = load_accounts(ACCOUNTS_PATH)

    if not rows and args.file is None:
        # batch mode needs accounts.ini
        raise SystemExit(
            f"accounts.ini is missing or empty. Copy "
            f"{ACCOUNTS_PATH}.template to {ACCOUNTS_PATH} and populate it "
            f"before running batch mode."
        )

    if args.file:
        return _run_single_file(args.file, rows, args.output)
    return _run_batch(rows, args.output)


if __name__ == "__main__":
    raise SystemExit(main())
