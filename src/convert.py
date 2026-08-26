#!/usr/bin/env python3
"""CLI: convert bank CSV exports to QFX for YNAB / Quicken import.

Everything happens in the app's own folder — drop bank CSVs next to
convert.py (or the .exe) and run. No setup step: the working folders
are created on demand.

Per batch run:
  1. Any .qfx already in the root (from a previous run) is moved into
     2_qfx_backup_files/ so the root only ever shows the latest results.
  2. Each .csv in the root is matched to an account, validated, and
     converted; the fresh .qfx is written to the root under the
     canonical name.
  3. Only after the QFX is safely on disk is the source CSV moved into
     1_downloaded_bank_files/ under the canonical name — so a file
     leaves the root if and only if it converted. Nothing is ever
     deleted; an accidental run can't cost a re-download.
  4. Files that fail stay in the root and are reported in
     logs/<timestamp>_run_errors.log.

Canonical filename convention:  YYYYMMDD_<bank>_<type>_<digits>[_(<note>)].csv

  20260507_bofa_cc_1234.csv               # BofA Credit Card, last-4
  20260507_bofa_credit-card_1234.csv      # same, canonical type token
  20260507_usaa_ca_4567.csv               # USAA Checking
  20260507_usaa_sa_75678.csv              # USAA Savings, 5-digit suffix
  20260507_usbank_ca_9876_(current).csv   # postfix annotation preserved
  20260507_bofa_cc_1234_(30-60-days-back).csv

Bank tokens (`bofa`, `usaa`, `usbank`) and type tokens (`cc`, `ca`,
`sa`, etc.) live in `banks.py` → BANK_ALIASES / ACCOUNT_TYPE_ALIASES.

Account matching is right-aligned: the trailing digits in the filename
must equal a full Account Number, or be a 4+-digit suffix of one. Middle
and left-aligned matches are never accepted.

Modes:

  1. Batch (no args)
       python convert.py
     The drop-and-convert flow described above.

  2. Rebuild
       python convert.py --rebuild
     Regenerate a QFX in the root for every CSV in
     1_downloaded_bank_files/ (conversion is deterministic, so this
     reproduces identical FITIDs). Use after deleting outputs or
     adding a new account/parser.

  3. Single file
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
    qfx_account_id,
)
from banks import (
    BANKS,
    Bank,
    known_account_type_tokens,
    resolve_account_type,
    resolve_bank,
)
from intake import (
    ARCHIVE_DIR,
    INBOX_DIR,
    IngestError,
    drain_dir,
    migrate_legacy_dirs,
    plan_ingest,
)
from ofx import write_qfx

QFX_BACKUP_DIR = Path("2_qfx_backup_files")
LOG_DIR = Path("logs")
# Pre-2026-08 layout kept outputs here; migrated into QFX_BACKUP_DIR.
LEGACY_OUTPUT = Path("qfx_converted_output")


class ResolutionError(Exception):
    """A single CSV could not be matched to an accounts.ini row.

    Multi-file modes (batch, --rebuild) catch these per-file, accumulate
    them, and write a run log at the end. Single-file mode (`-f`)
    re-raises as SystemExit so the user gets a fail-fast error.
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


def _convert_one(
    csv_path: Path, bank: Bank, acct_id: str, output: Optional[Path] = None
) -> int:
    txns = bank.parser(csv_path)
    if not txns:
        raise ResolutionError(f"parser produced no transactions from {csv_path}")
    account = replace(bank.defaults, acct_id=acct_id)
    out = output if output is not None else csv_path.with_suffix(".qfx")
    out.parent.mkdir(parents=True, exist_ok=True)
    qfx = write_qfx(account, txns)
    out.write_text(qfx, encoding="ascii", newline="")
    print(f"  {csv_path}  →  {out}  ({len(txns)} txns)")
    return len(txns)


def _resolve_via_filename(csv_path: Path, rows: List[dict]) -> Tuple[str, str]:
    """Filename → (qfx_account_id, bank_key) via accounts.ini. The
    returned id is what gets emitted as the QFX ACCTID — the row's
    Previous Account Number when set, else its Account Number.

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
    return qfx_account_id(row), bank_key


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


def _backup_previous_qfx() -> int:
    """Move every .qfx sitting in the root into 2_qfx_backup_files/ so
    the root only shows the results of the run about to happen. Nothing
    is deleted — an accidental run just tidies. Returns the count moved."""
    moved = 0
    for p in sorted(INBOX_DIR.iterdir()):
        if not (p.is_file() and p.suffix.lower() == ".qfx"):
            continue
        QFX_BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        dest = QFX_BACKUP_DIR / p.name
        n = 1
        while dest.exists():
            dest = QFX_BACKUP_DIR / f"{p.stem}_{n}{p.suffix}"
            n += 1
        p.rename(dest)
        moved += 1
    return moved


def _batch_prologue() -> None:
    """Shared start-of-run housekeeping for batch and rebuild modes:
    migrate the pre-2026-08 folder layout, sweep the root's previous
    QFX into the backup folder, and clear stale log files from previous
    days (same-day runs accumulate; the first run of a new day clears
    everything older)."""
    archived, pending = migrate_legacy_dirs()
    if archived:
        print(f"Migrated {archived} archived file(s) from csv_sources/ to {ARCHIVE_DIR}/")
    if pending:
        print(f"Moved {pending} unprocessed file(s) from downloaded/ to this folder")
    legacy_qfx = drain_dir(LEGACY_OUTPUT, QFX_BACKUP_DIR, ".qfx")
    if legacy_qfx:
        print(f"Migrated {legacy_qfx} QFX file(s) from {LEGACY_OUTPUT}/ to {QFX_BACKUP_DIR}/")

    backed_up = _backup_previous_qfx()
    if backed_up:
        print(f"Moved {backed_up} previous QFX file(s) to {QFX_BACKUP_DIR}/")

    purged = _purge_old_logs(datetime.now().strftime("%Y%m%d"))
    if purged:
        print(f"Cleared {purged} log file(s) from previous days")


def _run_batch(rows: List[dict], output_override: Optional[Path]) -> int:
    """For each CSV in the root: plan (match + validate), convert to a
    root-level QFX, then move the source into 1_downloaded_bank_files/
    under its canonical name. Any failure leaves the file in the root
    and logs the reason — a file leaves the root iff its QFX exists.

    Files already in the archive are NOT reconverted (use --rebuild for
    that), so the root only gains this run's results.
    """
    _batch_prologue()

    all_errors: List[Tuple[Path, str]] = []
    converted = 0
    txn_total = 0

    for csv_path in _list_csv_files(INBOX_DIR):
        try:
            plan = plan_ingest(csv_path, rows)
        except IngestError as e:
            all_errors.append((csv_path, str(e)))
            continue
        bank = BANKS[plan.bank_key]
        out = output_override
        if out is None:
            out = INBOX_DIR / plan.dest.with_suffix(".qfx").name
        try:
            n = _convert_one(csv_path, bank, plan.account_number, out)
        except ResolutionError as e:
            all_errors.append((csv_path, str(e)))
            continue
        except Exception as e:
            all_errors.append((csv_path, f"parser/writer failed: {e}"))
            continue
        converted += 1
        txn_total += n
        # Archive only after the QFX is safely on disk.
        try:
            ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
            csv_path.rename(plan.dest)
        except OSError as e:
            all_errors.append((csv_path, f"converted, but could not archive: {e}"))

    print(f"\nDone: {converted} file(s) converted, {txn_total} transactions.")
    log_path = _write_error_log(all_errors)
    _print_summary(all_errors, log_path)
    return 1 if all_errors else 0


def _run_rebuild(rows: List[dict], output_override: Optional[Path]) -> int:
    """Regenerate a root-level QFX for every CSV in the archive.
    Conversion is deterministic (same CSV → same FITIDs), so this
    reproduces the full output set at any time. The archive itself is
    never modified."""
    _batch_prologue()

    all_errors: List[Tuple[Path, str]] = []
    converted = 0
    txn_total = 0

    for csv_path in _list_csv_files(ARCHIVE_DIR):
        try:
            full_acct, bank_key = _resolve_via_filename(csv_path, rows)
        except ResolutionError as e:
            all_errors.append((csv_path, str(e)))
            continue
        bank = BANKS[bank_key]
        out = output_override
        if out is None:
            out = INBOX_DIR / csv_path.with_suffix(".qfx").name
        try:
            n = _convert_one(csv_path, bank, full_acct, out)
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
            "Convert bank CSV exports to QFX. With no arguments, converts every "
            "CSV in the current folder, writes the QFX beside it, and archives "
            "the source into 1_downloaded_bank_files/. Bad files stay put and "
            "are logged to logs/<timestamp>_run_errors.log."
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
        "--rebuild", action="store_true",
        help="regenerate every QFX from 1_downloaded_bank_files/ instead of "
             "converting new drops (deterministic — reproduces identical FITIDs).",
    )
    p.add_argument(
        "--list", action="store_true", help="list supported banks and exit",
    )
    args = p.parse_args(argv)

    rows = load_accounts(ACCOUNTS_PATH)

    if not rows and args.file is None:
        # batch/rebuild modes need accounts.ini
        raise SystemExit(
            f"accounts.ini is missing or empty. Copy "
            f"{ACCOUNTS_PATH}.template to {ACCOUNTS_PATH} and populate it "
            f"before running batch mode."
        )

    if args.file:
        return _run_single_file(args.file, rows, args.output)
    if args.rebuild:
        return _run_rebuild(rows, args.output)
    return _run_batch(rows, args.output)


if __name__ == "__main__":
    raise SystemExit(main())
