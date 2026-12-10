#!/usr/bin/env python3
"""CLI: convert bank CSV exports to QFX for YNAB / Quicken import.

Everything happens in the app's own folder — drop bank CSVs next to
convert.py (or the .exe) and run. No setup step: the working folders
are created on demand.

Per batch run (all-or-nothing):
  1. accounts.ini is checked; any mistake in it stops the run.
  2. EVERY .csv in the root is matched to an account, validated, and
     converted in memory. Nothing on disk is touched yet.
  3. If any file has a problem (no account match, wrong format, a row
     that can't be read), every problem is printed and written to
     logs/<timestamp>_run_errors.log, and NO files are written or
     moved. Fix or remove the reported files and run again.
  4. Otherwise: any .qfx already in the root (from a previous run) is
     moved into its account's subfolder of 2_qfx_backup_files/, each
     fresh .qfx is written to the root as
     "YYYYMMDD - <bank>_<type>_<last4>[_(<original name>)].qfx", and only
     after its QFX is safely on disk is the source CSV moved into
     1_downloaded_bank_files/ under the same name (.csv).
     Nothing is ever deleted; an accidental run can't cost a
     re-download.

Canonical filename convention:  "YYYYMMDD - <bank>_<type>_<last4>[_(<note>)].csv"
(the pre-2026-12 form YYYYMMDD_<bank>_<type>_<digits>[_(<note>)].csv is
still read everywhere; archived files in that form are renamed once)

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
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import List, Optional, Set, Tuple

from accounts import (
    DEFAULT_PATH as ACCOUNTS_PATH,
    bank_key_for,
    find_matching_rows,
    load_accounts,
    qfx_account_id,
    validate_accounts,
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
    build_canonical_stem,
    INBOX_DIR,
    IngestError,
    drain_dir,
    migrate_legacy_dirs,
    parse_canonical,
    plan_ingest,
    rename_old_style_archive,
)
from ofx import write_qfx

QFX_BACKUP_DIR = Path("2_qfx_backup_files")
LOG_DIR = Path("logs")
# Pre-2026-08 layout kept outputs here; migrated into QFX_BACKUP_DIR.
LEGACY_OUTPUT = Path("qfx_converted_output")


class ResolutionError(Exception):
    """A single CSV could not be matched to an accounts.ini row.

    Multi-file modes (batch, --rebuild) catch these per-file, accumulate
    them, and — if there are any — report them all and change nothing.
    Single-file mode (`-f`) re-raises as SystemExit so the user gets a
    fail-fast error.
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


def _parse_filename(
    name: str,
) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """Return (bank_token, account_type_token, digits) or (None, None, None)
    on no match. The filename stem must be a full canonical name:

        "YYYYMMDD - <bank>_<type>_<digits>[_(<note>)]"

    (the pre-2026-12 form YYYYMMDD_<bank>_<type>_<digits>[_(<note>)] is
    still accepted). The note annotates the export window and does not
    affect matching."""
    parts = parse_canonical(Path(name).stem)
    if parts:
        return parts[1], parts[2], parts[3]
    return None, None, None


@dataclass(frozen=True)
class _Job:
    """One fully-prepared conversion: the QFX text is already built in
    memory, so the write phase cannot hit a matching/parsing error."""
    src: Path
    out: Path                 # where the QFX goes
    qfx: str                  # complete QFX file contents
    txn_count: int
    archive_dest: Optional[Path] = None   # where src moves afterwards (batch only)


def _build_qfx(csv_path: Path, bank: Bank, acct_id: str) -> Tuple[str, int]:
    """Parse the CSV and render the QFX text. Touches nothing on disk."""
    txns = bank.parser(csv_path)
    if not txns:
        raise ResolutionError(f"parser produced no transactions from {csv_path}")
    account = replace(bank.defaults, acct_id=acct_id)
    return write_qfx(account, txns), len(txns)


def _write_job(job: _Job) -> None:
    job.out.parent.mkdir(parents=True, exist_ok=True)
    job.out.write_text(job.qfx, encoding="ascii", newline="")
    print(f"  {job.src}  →  {job.out}  ({job.txn_count} txns)")


def _convert_one(
    csv_path: Path, bank: Bank, acct_id: str, output: Optional[Path] = None
) -> int:
    qfx, n = _build_qfx(csv_path, bank, acct_id)
    out = output if output is not None else csv_path.with_suffix(".qfx")
    _write_job(_Job(csv_path, out, qfx, n))
    return n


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
            f"'YYYYMMDD - <bank>_<type>_<digits>[_(<note>)].csv' "
            f"(e.g. '20260507 - bofa_cc_1234.csv') — the 8-digit date, bank "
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
        f.write(f"{len(errors)} file(s) had problems\n")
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


def _report_problems(
    errors: List[Tuple[Path, str]], ready: int, changed: bool
) -> None:
    """Print every problem, then a one-line summary pointing at the log.
    `ready` = files that were fine; `changed` = whether the write phase
    ran (False = the run stopped before touching any file)."""
    if not errors:
        return
    n = len(errors)
    plural = "s" if n != 1 else ""
    sys.stdout.flush()
    print()
    for path, reason in errors:
        print(f"  ✗ {path.name}: {reason}")
    log_path = _write_error_log(errors)
    if changed:
        print(f"\n{n} file{plural} did not convert — see {log_path}")
        return
    if ready:
        print(
            f"  ({ready} other file{'s' if ready != 1 else ''} had no "
            f"problems and will convert once the above is fixed.)"
        )
    print(
        f"\n{n} file{plural} did not convert, so NOTHING was converted "
        f"or moved. Fix or remove the file{plural} listed above and run "
        f"again — see {log_path}"
    )


def _qfx_out_for(csv_name: str, taken: Set[Path]) -> Path:
    """Root-level QFX path for a canonically-named CSV: the same
    "YYYYMMDD - <bank>_<type>_<last4>[_(<note>)]" name with .qfx. Two CSVs
    whose names shorten alike (e.g. old-style full number vs last 4)
    get `_1`, `_2`, ... so neither overwrites the other. Reserved in
    `taken`."""
    stem = Path(csv_name).stem
    parts = parse_canonical(stem)
    if parts:
        stem = build_canonical_stem(*parts)
    out = INBOX_DIR / f"{stem}.qfx"
    n = 1
    while out in taken:
        out = INBOX_DIR / f"{stem}_{n}.qfx"
        n += 1
    taken.add(out)
    return out


def _backup_dest(name: str) -> Path:
    """Where a QFX called `name` belongs in the backup folder:

        2_qfx_backup_files/<bank>_<type>_<last4>/<same name>

    One subfolder per account; the file keeps its
    "YYYYMMDD - <bank>_<type>_<last4>[_(<original name>)].qfx" name. A QFX
    still carrying the pre-2026-12 name is renamed to that form on the
    way. A name already taken gets `_1`, `_2`, ... A QFX whose name the
    app doesn't recognise stays directly in the backup folder under its
    own name. Never returns an existing path."""
    path = Path(name)
    parts = parse_canonical(path.stem)
    if parts:
        _date, bank, type_, digits, _note = parts
        folder = QFX_BACKUP_DIR / f"{bank.lower()}_{type_.lower()}_{digits[-4:]}"
        stem = build_canonical_stem(*parts)
    else:
        folder, stem = QFX_BACKUP_DIR, path.stem
    dest = folder / f"{stem}{path.suffix.lower()}"
    n = 1
    while dest.exists():
        dest = folder / f"{stem}_{n}{path.suffix.lower()}"
        n += 1
    return dest


def _backup_previous_qfx() -> int:
    """Move every .qfx sitting in the root into its per-account
    subfolder of 2_qfx_backup_files/ (see _backup_dest) so the root only
    shows the results of the run about to happen. Recognisable QFX left
    loose in the backup folder by older versions are filed into their
    subfolders at the same time. Nothing is deleted — an accidental run
    just tidies. Returns the count moved out of the root."""
    def qfx_in(folder: Path) -> List[Path]:
        if not folder.is_dir():
            return []
        return sorted(
            p for p in folder.iterdir()
            if p.is_file() and p.suffix.lower() == ".qfx"
        )

    loose = [p for p in qfx_in(QFX_BACKUP_DIR) if parse_canonical(p.stem)]
    moved = 0
    for p in loose + qfx_in(INBOX_DIR):
        dest = _backup_dest(p.name)
        dest.parent.mkdir(parents=True, exist_ok=True)
        p.rename(dest)
        if p.parent != QFX_BACKUP_DIR:
            moved += 1
    return moved


def _batch_prologue() -> None:
    """Start-of-run housekeeping for batch and rebuild modes, done
    BEFORE planning: migrate the pre-2026-08 folder layout (so legacy
    pending files are part of this run) and clear the app's own stale
    log files from previous days. Bank files and QFX are not touched
    here — see _sweep_previous_qfx()."""
    archived, pending = migrate_legacy_dirs()
    if archived:
        print(f"Migrated {archived} archived file(s) from csv_sources/ to {ARCHIVE_DIR}/")
    if pending:
        print(f"Moved {pending} unprocessed file(s) from downloaded/ to this folder")
    legacy_qfx = drain_dir(LEGACY_OUTPUT, QFX_BACKUP_DIR, ".qfx")
    if legacy_qfx:
        print(f"Migrated {legacy_qfx} QFX file(s) from {LEGACY_OUTPUT}/ to {QFX_BACKUP_DIR}/")

    purged = _purge_old_logs(datetime.now().strftime("%Y%m%d"))
    if purged:
        print(f"Cleared {purged} log file(s) from previous days")


def _sweep_previous_qfx() -> None:
    """Start of the write phase — only reached when every file planned
    cleanly: move the previous run's QFX out of the root."""
    backed_up = _backup_previous_qfx()
    if backed_up:
        print(f"Moved {backed_up} previous QFX file(s) to {QFX_BACKUP_DIR}/")
    renamed = rename_old_style_archive()
    if renamed:
        print(
            f"Renamed {renamed} saved download(s) in {ARCHIVE_DIR}/ to the "
            f"'YYYYMMDD - ' naming"
        )


def _prepare(
    csv_path: Path, bank: Bank, acct_id: str, out: Path,
    archive_dest: Optional[Path], errors: List[Tuple[Path, str]],
) -> Optional[_Job]:
    """Build one job in memory; on failure record the reason and return
    None."""
    try:
        qfx, n = _build_qfx(csv_path, bank, acct_id)
    except ResolutionError as e:
        errors.append((csv_path, str(e)))
    except Exception as e:
        errors.append((csv_path, f"could not read the file: {e}"))
    else:
        return _Job(csv_path, out, qfx, n, archive_dest)
    return None


def _execute(jobs: List[_Job], errors: List[Tuple[Path, str]]) -> int:
    """Shared tail of batch and rebuild. If planning found any problem,
    report and change nothing; otherwise write every QFX and archive
    its source."""
    if errors:
        _report_problems(errors, ready=len(jobs), changed=False)
        return 1

    _sweep_previous_qfx()
    write_errors: List[Tuple[Path, str]] = []
    converted = 0
    txn_total = 0
    for job in jobs:
        try:
            _write_job(job)
        except OSError as e:
            write_errors.append((job.src, f"could not write {job.out}: {e}"))
            continue
        converted += 1
        txn_total += job.txn_count
        if job.archive_dest is None:
            continue
        # Archive only after the QFX is safely on disk.
        try:
            job.archive_dest.parent.mkdir(parents=True, exist_ok=True)
            job.src.rename(job.archive_dest)
        except OSError as e:
            write_errors.append((job.src, f"converted, but could not archive: {e}"))

    print(f"\nDone: {converted} file(s) converted, {txn_total} transactions.")
    _report_problems(write_errors, ready=0, changed=True)
    return 1 if write_errors else 0


def _run_batch(rows: List[dict], output_override: Optional[Path]) -> int:
    """All-or-nothing: plan (match + validate + parse) EVERY CSV in the
    root in memory first. Any problem → report them all and change
    nothing. Otherwise write each QFX to the root, then move its source
    into 1_downloaded_bank_files/ under its canonical name.

    Files already in the archive are NOT reconverted (use --rebuild for
    that), so the root only gains this run's results.
    """
    _batch_prologue()

    errors: List[Tuple[Path, str]] = []
    jobs: List[_Job] = []
    taken: Set[Path] = set()
    outs: Set[Path] = set()

    for csv_path in _list_csv_files(INBOX_DIR):
        try:
            plan = plan_ingest(csv_path, rows, taken=taken)
        except IngestError as e:
            errors.append((csv_path, str(e)))
            continue
        out = output_override
        if out is None:
            out = _qfx_out_for(plan.dest.name, outs)
        job = _prepare(
            csv_path, BANKS[plan.bank_key], plan.account_number, out,
            plan.dest, errors,
        )
        if job:
            jobs.append(job)

    return _execute(jobs, errors)


def _run_rebuild(rows: List[dict], output_override: Optional[Path]) -> int:
    """Regenerate a root-level QFX for every CSV in the archive.
    Conversion is deterministic (same CSV → same FITIDs), so this
    reproduces the full output set at any time. The archive itself is
    never modified. All-or-nothing, like batch mode."""
    _batch_prologue()

    errors: List[Tuple[Path, str]] = []
    jobs: List[_Job] = []
    outs: Set[Path] = set()

    for csv_path in _list_csv_files(ARCHIVE_DIR):
        try:
            full_acct, bank_key = _resolve_via_filename(csv_path, rows)
        except ResolutionError as e:
            errors.append((csv_path, str(e)))
            continue
        out = output_override
        if out is None:
            out = _qfx_out_for(csv_path.name, outs)
        job = _prepare(csv_path, BANKS[bank_key], full_acct, out, None, errors)
        if job:
            jobs.append(job)

    return _execute(jobs, errors)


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
    except (ResolutionError, ValueError) as e:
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
            "the source into 1_downloaded_bank_files/. All-or-nothing: if any "
            "file has a problem, every problem is reported (and logged to "
            "logs/<timestamp>_run_errors.log) and no files are changed."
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

    ini_problems = validate_accounts(rows, BANKS)
    if ini_problems:
        raise SystemExit(
            f"{ACCOUNTS_PATH} has {len(ini_problems)} problem(s) — fix "
            f"them and run again (nothing was changed):\n"
            + "\n".join(f"  - {m}" for m in ini_problems)
        )

    if args.file:
        return _run_single_file(args.file, rows, args.output)
    if args.rebuild:
        return _run_rebuild(rows, args.output)
    return _run_batch(rows, args.output)


if __name__ == "__main__":
    raise SystemExit(main())
