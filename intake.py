"""Auto-ingest bank CSV exports from the `downloaded/` directory.

Workflow:
  1. User drops bank exports (whatever filenames the bank uses) into
     ./downloaded/. The names usually contain the account number or a
     trailing 4+-digit suffix that uniquely identifies the account.
  2. Batch mode (`python convert.py` with no args) calls
     ingest_downloaded() before doing any conversions.
  3. For each .csv in downloaded/, find a digit run in the filename
     that matches exactly one Account Number in accounts.ini (full or
     4+-digit suffix).
  4. Move the file to csv_sources/ (flat — no per-bank subdir) with
     the canonical name
            YYYYMMDD_<bank>_<type>_<digits>_(<note>).csv
     where:
       YYYYMMDD - file's mtime
       <bank>   - bank token from BANKS (e.g., bofa, usaa, usbank)
       <type>   - the bank's preferred short type token (cc, ca, sa, ...)
       <digits> - the digit run that matched
       <note>   - the rest of the original stem with leading/trailing
                  non-alphanumerics stripped; internal punctuation is
                  preserved. Empty if nothing remains.
  5. If the destination filename already exists, append `_1`, `_2`,
     etc. inside the parens until unique:
            YYYYMMDD_<bank>_<type>_<digits>_(<note>_1).csv

Files that don't match any account in accounts.ini are LEFT in
downloaded/ and reported as errors. Files are moved (not copied) when
matched. Nothing under csv_sources/ or qfx_converted_output/ is ever
deleted by the program — cleanup is the user's job.
"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from accounts import MIN_SUFFIX_LEN, bank_key_for, find_matching_rows
from banks import BANKS, PREFERRED_TYPE_TOKEN, resolve_account_type, resolve_bank

DOWNLOADED_DIR = Path("downloaded")
CSV_SOURCES = Path("csv_sources")

_DIGIT_RUN_RE = re.compile(r"\d+")
_EDGE_PUNCT_RE = re.compile(r"^[^A-Za-z0-9]+|[^A-Za-z0-9]+$")
# Canonical form already produced by a previous ingest:
#   YYYYMMDD_<bank>_<type>_<digits>[_(<note>)]
_CANONICAL_RE = re.compile(
    r"(\d{8})_([a-zA-Z][a-zA-Z0-9-]*)_([a-zA-Z][a-zA-Z0-9-]*)_(\d{2,})(?:_\(([^)]*)\))?"
)


def _all_digit_runs(stem: str) -> List[str]:
    """Return digit runs ≥ MIN_SUFFIX_LEN from `stem`, longest-first
    (then by appearance order). Used to prioritise the most likely
    account-number candidate when a filename has multiple digit groups."""
    runs = _DIGIT_RUN_RE.findall(stem)
    long_enough = [r for r in runs if len(r) >= MIN_SUFFIX_LEN]
    # Stable sort by descending length, preserving original order otherwise.
    return sorted(long_enough, key=lambda r: -len(r))


def _match_filename_to_row(
    stem: str, rows: List[Dict[str, str]]
) -> Tuple[Optional[Dict[str, str]], Optional[str], List[str]]:
    """Find the digit run in `stem` that uniquely identifies one account.

    Returns (matched_row, matched_digit_run, all_runs). The matched_row /
    digit are None when no run uniquely identifies an account or when
    multiple distinct accounts are matched (ambiguous).
    """
    runs = _all_digit_runs(stem)
    if not runs:
        return None, None, runs

    found: list[Tuple[Dict[str, str], str]] = []
    seen_account: set[str] = set()
    for run in runs:
        rs = find_matching_rows(run, rows)
        if len(rs) != 1:
            # 0 = no match; >1 = ambiguous run, skip and let a longer one resolve
            continue
        row = rs[0]
        if row["account_number"] in seen_account:
            continue
        seen_account.add(row["account_number"])
        found.append((row, run))

    if len(found) == 1:
        return found[0][0], found[0][1], runs
    return None, None, runs


def _extract_note(stem: str, matched_run: str) -> str:
    """Remove the first occurrence of `matched_run` from `stem`, then strip
    leading and trailing non-alphanumeric characters. Internal punctuation
    is preserved.

      April2026_1234       → April2026
      April_2026_1234      → April_2026
      bk_download_001      → bk_download
      1234_April2026       → April2026
      _1234_April2026_     → April2026
    """
    note = stem.replace(matched_run, "", 1)
    return _EDGE_PUNCT_RE.sub("", note)


def build_canonical_stem(
    date: str,
    bank_token: str,
    type_token: str,
    digits: str,
    note: str,
    n: int = 0,
) -> str:
    """Compose the destination filename stem (no .csv extension):
    YYYYMMDD_<bank>_<type>_<digits>[_(<note>)]"""
    base = f"{date}_{bank_token}_{type_token}_{digits}"
    if n == 0:
        return f"{base}_({note})" if note else base
    if note:
        return f"{base}_({note}_{n})"
    return f"{base}_({n})"


def _find_unique_dest(
    target_dir: Path,
    date: str,
    bank_token: str,
    type_token: str,
    digits: str,
    note: str,
) -> Path:
    """Return a destination Path that doesn't collide with an existing
    file by appending `_1`, `_2`, ... inside the parens as needed."""
    n = 0
    while True:
        stem = build_canonical_stem(date, bank_token, type_token, digits, note, n)
        candidate = target_dir / f"{stem}.csv"
        if not candidate.exists():
            return candidate
        n += 1


def ingest_downloaded(
    rows: List[Dict[str, str]],
    downloaded_dir: Path = DOWNLOADED_DIR,
    csv_sources: Path = CSV_SOURCES,
) -> Tuple[int, List[Tuple[Path, str]]]:
    """Move and rename matchable CSVs from `downloaded_dir` into
    `csv_sources/` (flat). Returns (count_moved, errors)."""
    if not downloaded_dir.is_dir():
        return 0, []

    moved = 0
    errors: List[Tuple[Path, str]] = []

    csvs = sorted(
        p for p in downloaded_dir.iterdir()
        if p.is_file() and p.suffix.lower() == ".csv"
    )

    for src in csvs:
        stem = src.stem

        # Already-canonical name: extract the parts directly instead of
        # treating the date prefix and existing (note) as content to
        # rebuild. This makes ingest idempotent — moving a file from
        # csv_sources/ back to downloaded/ and re-running won't stack
        # `(...)_(...)` wrappers.
        canon = _CANONICAL_RE.fullmatch(stem)
        if canon:
            date_part, bank_tok, type_tok, digits, existing_note = canon.groups()
            canonical_bank = resolve_bank(bank_tok)
            if canonical_bank is None:
                errors.append((src, f"canonical filename has unknown bank token '{bank_tok}'"))
                continue
            canonical_type = resolve_account_type(type_tok)
            if canonical_type is None:
                errors.append((src, f"canonical filename has unknown type token '{type_tok}'"))
                continue
            scoped = [
                r for r in rows
                if r.get("bank", "").lower() == canonical_bank.lower()
                and r.get("account_type", "").lower() == canonical_type.lower()
            ]
            matches = find_matching_rows(digits, scoped)
            if len(matches) != 1:
                errors.append((src,
                    f"canonical filename digits '{digits}' did not match a "
                    f"single {canonical_bank} {canonical_type} account in "
                    f"accounts.ini ({len(matches)} matches)"))
                continue
            row = matches[0]
            bank_key = bank_key_for(row, BANKS)
            if bank_key is None:
                errors.append((src,
                    f"matched account but no parser registered for "
                    f"{row.get('bank')}/{row.get('account_type')}"))
                continue
            bank = BANKS[bank_key]
            if bank.validator:
                err = bank.validator(src)
                if err:
                    errors.append((src,
                        f"format validation failed for "
                        f"{bank.bank_label} {bank.account_type_label}: {err}"))
                    continue
            csv_sources.mkdir(parents=True, exist_ok=True)
            note = existing_note or ""
            dest = _find_unique_dest(csv_sources, date_part, bank_tok, type_tok, digits, note)
            src.rename(dest)
            moved += 1
            print(f"  ingest (canonical): {src} → {dest}")
            continue

        row, matched_run, all_runs = _match_filename_to_row(stem, rows)
        if row is None:
            if not all_runs:
                reason = (
                    f"no digit sequence of {MIN_SUFFIX_LEN}+ characters "
                    f"found in filename"
                )
            else:
                reason = (
                    f"digit sequences {all_runs} did not uniquely match a "
                    f"single Account Number in accounts.ini "
                    f"(no match, or matches in multiple banks)"
                )
            errors.append((src, reason))
            continue

        bank_key = bank_key_for(row, BANKS)
        if bank_key is None:
            errors.append((src,
                f"matched account {row['account_number']} but no parser "
                f"is registered for {row.get('bank')!r} / "
                f"{row.get('account_type')!r} in banks.py"))
            continue

        bank = BANKS[bank_key]

        # Format validation: header must match what the bank's parser
        # expects. Catches "the bank changed their export format" or a
        # mis-routed file (e.g., a USAA-shaped CSV whose digits happened
        # to suffix-match a BofA account). Fail here means the file
        # stays in downloaded/ — csv_sources/ remains a trusted archive
        # of files that have all passed format QA.
        if bank.validator:
            err = bank.validator(src)
            if err:
                errors.append((src,
                    f"format validation failed for "
                    f"{bank.bank_label} {bank.account_type_label}: {err}"))
                continue

        type_token = PREFERRED_TYPE_TOKEN.get(bank.account_type_label)
        if not type_token:
            errors.append((src,
                f"no preferred token for account type "
                f"{bank.account_type_label!r} in banks.py → "
                f"PREFERRED_TYPE_TOKEN"))
            continue

        date = datetime.fromtimestamp(src.stat().st_mtime).strftime("%Y%m%d")
        note = _extract_note(stem, matched_run)
        csv_sources.mkdir(parents=True, exist_ok=True)
        dest = _find_unique_dest(
            csv_sources, date, bank.bank_token, type_token, matched_run, note
        )
        src.rename(dest)
        moved += 1
        print(f"  ingest: {src} → {dest}")

    return moved, errors
