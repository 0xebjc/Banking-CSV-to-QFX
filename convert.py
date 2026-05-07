#!/usr/bin/env python3
"""CLI: convert bank CSV exports to QFX for YNAB / Quicken import.

Filename convention:  YYYYMMDD_<type-token>_<digits>[_(<note>)].csv

  20260507_cc_1234.csv               # Credit Card, last-4 of account
  20260507_credit-card_1234.csv      # same, full canonical token
  20260507_ca_4567.csv               # Checking
  20260507_sa_75678.csv              # Savings, 5-digit suffix
  20260507_cc_1234_(current).csv     # postfix annotation — preserved in output
  20260507_cc_1234_(30-60-days-back).csv

Account matching is right-aligned: the trailing digits in the filename
must equal a full Account Number, or be a 4+-digit suffix of one. Middle
and left-aligned matches are never accepted.

Modes:

  1. Batch (no args)
       python convert.py
     Walks every csv_sources/<bank>/*.csv. Bad files are logged to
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


def _find_bank_dir(canonical_csv_dir: str) -> Optional[Path]:
    """Locate csv_sources/<canonical_csv_dir>/ with case-insensitive
    matching, so the user's `BofA/` works the same as the registry's
    canonical `bofa/`."""
    if not CSV_SOURCES.is_dir():
        return None
    target = canonical_csv_dir.lower()
    for d in CSV_SOURCES.iterdir():
        if d.is_dir() and d.name.lower() == target:
            return d
    return None


def _list_banks() -> None:
    print("Supported banks:")
    width = max(len(k) for k in BANKS)
    for key, bank in sorted(BANKS.items()):
        print(f"  {key:<{width}}  {bank.display_name}  (csv dir: {bank.csv_dir})")


# Filename: YYYYMMDD_<type-token>_<digits>[_(<note>)].csv
#
# Strict format:
#   - MUST start with an 8-digit date (YYYYMMDD)
#   - Then _<type-token>_<digits>
#   - Optional _(<note>) postfix annotating the export window
#     (e.g. "current", "last-30-days", "30-60-days-back"). Any text other
#     than `)` is allowed inside the parens. The note is preserved
#     through to the output .qfx filename but does not affect account
#     matching.
# Used with re.fullmatch so any extra text rejects the filename.
_FILENAME_RE = re.compile(
    r"\d{8}_([a-zA-Z][a-zA-Z0-9-]*)_(\d{2,})(?:_\([^)]*\))?"
)


def _parse_filename(name: str) -> Tuple[Optional[str], Optional[str]]:
    """Return (account_type_token, digits) or (None, None) on no match.
    The filename stem must fully match YYYYMMDD_<token>_<digits>[_(<note>)]."""
    m = _FILENAME_RE.fullmatch(Path(name).stem)
    if m:
        return m.group(1), m.group(2)
    return None, None


def _output_path_for(input_csv: Path) -> Path:
    """csv_sources/<bank>/foo.csv → qfx_converted_output/<bank>/foo.qfx.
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
    raw_token, digits = _parse_filename(csv_path.name)
    if not raw_token or not digits:
        raise ResolutionError(
            f"filename does not match YYYYMMDD_<type-token>_<digits>[_(<note>)].csv "
            f"(e.g. 20260507_cc_1234.csv or 20260507_cc_1234_(current).csv) — "
            f"the 8-digit date prefix, type token, and digits are all required"
        )

    canonical_type = resolve_account_type(raw_token)
    if canonical_type is None:
        valid = ", ".join(known_account_type_tokens())
        raise ResolutionError(
            f"filename type token '{raw_token}' is not a known account type. "
            f"Allowed: {valid}"
        )

    by_type = [
        r for r in rows
        if r.get("account_type", "").strip().lower() == canonical_type.lower()
    ]
    if not by_type:
        raise ResolutionError(
            f"filename says this is a {canonical_type} account, but "
            f"accounts.ini has no row with Account Type='{canonical_type}'"
        )

    matches = find_matching_rows(digits, by_type)
    if len(matches) == 1:
        row = matches[0]
    elif len(matches) > 1:
        nums = ", ".join(r["account_number"] for r in matches)
        raise ResolutionError(
            f"digits '{digits}' match multiple {canonical_type} accounts "
            f"({nums}). Rename the file with a longer suffix or the full "
            f"Account Number to disambiguate"
        )
    else:
        # Try a global match — if those digits belong to a different
        # account type, point the user at the right folder/token.
        other = find_matching_rows(digits, rows)
        if other:
            first = other[0]
            raise ResolutionError(
                f"no {canonical_type} account with digits '{digits}' in "
                f"accounts.ini, but those digits match a "
                f"{first.get('bank')} {first.get('account_type')} account "
                f"({first['account_number']}) — check the filename's type "
                f"token (or which folder you put the file in)"
            )
        raise ResolutionError(
            f"no {canonical_type} account with digits '{digits}' in "
            f"accounts.ini — add the account or rename the file"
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


def _process_dir(
    bank_dir: Path,
    rows: List[dict],
    output_override: Optional[Path],
) -> Tuple[int, int, List[Tuple[Path, str]]]:
    """Process every CSV in one bank dir. Returns (converted, txn_total, errors).

    The directory must already be confirmed as a registered bank dir;
    callers do that filtering. Inside, the file's resolved bank
    (from filename → accounts.ini) must agree with this directory's
    bank — anything else is logged as a "wrong directory" error.
    """
    errors: List[Tuple[Path, str]] = []
    converted = 0
    txn_total = 0
    for csv_path in _list_csv_files(bank_dir):
        try:
            full_acct, resolved_key = _resolve_via_filename(csv_path, rows)
        except ResolutionError as e:
            errors.append((csv_path, str(e)))
            continue
        resolved_bank = BANKS[resolved_key]
        if resolved_bank.csv_dir.lower() != bank_dir.name.lower():
            errors.append((
                csv_path,
                f"resolves to {resolved_bank.bank_label} "
                f"{resolved_bank.account_type_label} but is sitting under "
                f"csv_sources/{bank_dir.name}/ — move it under "
                f"csv_sources/{resolved_bank.csv_dir}/",
            ))
            continue
        try:
            n = _convert_one(csv_path, resolved_bank, full_acct, output_override)
            converted += 1
            txn_total += n
        except ResolutionError as e:
            errors.append((csv_path, str(e)))
        except Exception as e:
            errors.append((csv_path, f"parser/writer failed: {e}"))
    return converted, txn_total, errors


def _run_batch(rows: List[dict], output_override: Optional[Path]) -> int:
    """Walk csv_sources/<bank>/*.csv across all registered banks.
    Per-file errors are logged and the file is skipped; good files still
    convert.

    Before converting, runs ingest_downloaded() to move and rename any
    new CSVs the user has dropped into ./downloaded/. Ingest errors are
    merged into the run's error log alongside any conversion failures.
    """
    if not CSV_SOURCES.is_dir():
        print(f"no {CSV_SOURCES}/ directory present", file=sys.stderr)
        return 2

    moved, ingest_errors = ingest_downloaded(rows)
    if moved:
        print(f"Ingested {moved} file(s) from downloaded/")

    registered_dirs_ci = {b.csv_dir.lower() for b in BANKS.values()}
    all_errors: List[Tuple[Path, str]] = list(ingest_errors)
    total_converted = 0
    total_txns = 0

    for bank_dir in sorted(p for p in CSV_SOURCES.iterdir() if p.is_dir()):
        if bank_dir.name.lower() not in registered_dirs_ci:
            for stray in _list_csv_files(bank_dir):
                all_errors.append((
                    stray,
                    f"csv_sources/{bank_dir.name}/ is not a registered bank directory",
                ))
            continue
        c, t, e = _process_dir(bank_dir, rows, output_override)
        total_converted += c
        total_txns += t
        all_errors.extend(e)

    print(f"\nDone: {total_converted} file(s) converted, {total_txns} transactions.")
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
