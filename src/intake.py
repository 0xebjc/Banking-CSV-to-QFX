"""Plan the ingest of bank CSV exports dropped next to the app.

Workflow (driven by convert.py batch mode):
  1. User drops bank exports (whatever filenames the bank uses) into the
     app's own folder — right next to the .exe / convert.py. No setup
     run is needed; the app creates its folders on demand.
  2. For each .csv in the root, plan_ingest() finds a digit run in
     the filename that matches exactly one Account Number in
     accounts.ini (full or 4+-digit suffix), validates the file body
     against the bank's expected CSV schema, and computes the canonical
     destination in the originals archive:
            "1_downloaded_bank_files/YYYYMMDD - <bank>_<type>_<last4>_(<note>).csv"
     where:
       YYYYMMDD - file's mtime
       <bank>   - bank token from BANKS (e.g., bofa, usaa, usbank)
       <type>   - the bank's preferred short type token (cc, ca, sa, ...)
       <last4>  - last 4 of the digit run that matched
       <note>   - the original filename (without .csv), kept whole
                  exactly as the bank named it.
  3. convert.py plans and converts EVERY dropped file in memory first.
     If any file has a problem, the problems are reported and nothing
     on disk changes. Otherwise each QFX is written to the root and
     only then is its source moved into the archive under the planned
     name. A file leaves the root if and only if its QFX exists.
  4. If the destination filename already exists, append `_1`, `_2`,
     etc. until unique.

The conversion pipeline never modifies or deletes files under
1_downloaded_bank_files/, so an accidental run can never cost a
re-download. (Files still carrying the pre-2026-12 name are renamed
once to the current form — see rename_old_style_archive().)
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from accounts import (
    MIN_SUFFIX_LEN,
    bank_key_for,
    find_matching_rows,
    qfx_account_id,
)
from banks import BANKS, PREFERRED_TYPE_TOKEN, resolve_account_type, resolve_bank

INBOX_DIR = Path(".")
ARCHIVE_DIR = Path("1_downloaded_bank_files")

# Pre-2026-08 layout: inputs in downloaded/, canonical archive in
# csv_sources/. migrate_legacy_dirs() folds both into the new layout once.
LEGACY_CSV_SOURCES = Path("csv_sources")
LEGACY_DOWNLOADED = Path("downloaded")

_DIGIT_RUN_RE = re.compile(r"\d+")
# Canonical name the app gives every file it keeps:
#   "YYYYMMDD - <bank>_<type>_<last4>[_(<original filename>)][_N]"
# The original filename may itself contain parentheses — the note runs
# to the LAST ")" in the name.
_CANONICAL_RE = re.compile(
    r"(\d{8}) - ([a-zA-Z][a-zA-Z0-9-]*)_([a-zA-Z][a-zA-Z0-9-]*)_(\d{2,})"
    r"(?:_\((.*)\))?(?:_\d+)?"
)
# The form used before 2026-12, still understood everywhere a name is read:
#   YYYYMMDD_<bank>_<type>_<digits>[_(<note>)]
_OLD_CANONICAL_RE = re.compile(
    r"(\d{8})_([a-zA-Z][a-zA-Z0-9-]*)_([a-zA-Z][a-zA-Z0-9-]*)_(\d{2,})"
    r"(?:_\(([^)]*)\))?(?:_\d+)?"
)


def parse_canonical(stem: str) -> Optional[Tuple[str, str, str, str, str]]:
    """Split a canonical filename stem (current or pre-2026-12 form)
    into (date, bank_token, type_token, digits, note); None if `stem`
    is in neither form. `note` is "" when absent."""
    m = _CANONICAL_RE.fullmatch(stem) or _OLD_CANONICAL_RE.fullmatch(stem)
    if not m:
        return None
    date, bank, type_, digits, note = m.groups()
    return date, bank, type_, digits, note or ""


class IngestError(Exception):
    """A single dropped CSV could not be matched/validated. The file
    stays in the root; the caller logs the reason."""


@dataclass(frozen=True)
class IngestPlan:
    """Everything convert.py needs to convert one dropped file and
    archive it afterwards."""
    src: Path             # the file as dropped into the root
    dest: Path            # canonical destination under 1_downloaded_bank_files/
    bank_key: str         # key into BANKS for parser/defaults
    account_number: str   # id to emit as the QFX ACCTID (the row's Previous
                          # Account Number when set, else its Account Number)


def drain_dir(src_dir: Path, dest_dir: Path, suffix: str) -> int:
    """Move every `suffix` file from src_dir into dest_dir (created on
    demand; name collisions get a `_1`, `_2`, ... stem suffix), then
    remove src_dir if nothing but a .gitkeep remains. Returns the count
    of files moved."""
    if not src_dir.is_dir():
        return 0
    moved = 0
    for p in sorted(src_dir.iterdir()):
        if not (p.is_file() and p.suffix.lower() == suffix):
            continue
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / p.name
        n = 1
        while dest.exists():
            dest = dest_dir / f"{p.stem}_{n}{p.suffix}"
            n += 1
        p.rename(dest)
        moved += 1
    gitkeep = src_dir / ".gitkeep"
    if gitkeep.is_file():
        gitkeep.unlink()
    try:
        src_dir.rmdir()
    except OSError:
        pass  # non-matching stragglers — leave the dir for the user to inspect
    return moved


def migrate_legacy_dirs(archive_dir: Path = ARCHIVE_DIR) -> Tuple[int, int]:
    """One-time migration from the pre-2026-08 layout. Returns
    (archived, pending):
      - csv_sources/*.csv  → archive (names unchanged — already canonical;
        NOT reconverted, their QFX already exist)
      - downloaded/*.csv   → root (unprocessed inputs; this run's batch
        picks them up)
    """
    archived = drain_dir(LEGACY_CSV_SOURCES, archive_dir, ".csv")
    pending = drain_dir(LEGACY_DOWNLOADED, INBOX_DIR, ".csv")
    return archived, pending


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


def _match_by_content(
    src: Path, rows: List[Dict[str, str]]
) -> Tuple[Optional[Dict[str, str]], Optional[str]]:
    """Fallback for filenames with no usable account digits (e.g. a bank
    that exports plain `transactions.csv`): validate the file BODY
    against each account's bank schema. If exactly one account's format
    matches, route there. Ambiguous (two accounts share a schema, like
    USAA checking + savings) or no match → (None, None) and the caller
    reports the filename-based error."""
    matched: list[Tuple[Dict[str, str], str]] = []
    for r in rows:
        key = bank_key_for(r, BANKS)
        if key is None:
            continue
        bank = BANKS[key]
        if bank.validator and bank.validator(src) is None:
            matched.append((r, key))
    if len(matched) == 1:
        return matched[0]
    return None, None


def build_canonical_stem(
    date: str,
    bank_token: str,
    type_token: str,
    digits: str,
    note: str,
    n: int = 0,
) -> str:
    """Compose a canonical filename stem (no extension):

        "YYYYMMDD - <bank>_<type>_<last4>[_(<note>)]"

    `note` is the bank's original filename, set off in parentheses and
    otherwise untouched. `digits` is shortened to its last 4; `n` > 0
    appends `_n` to keep names unique."""
    stem = f"{date} - {bank_token.lower()}_{type_token.lower()}_{digits[-4:]}"
    if note:
        stem += f"_({note})"
    if n:
        stem += f"_{n}"
    return stem


def _find_unique_dest(
    target_dir: Path,
    date: str,
    bank_token: str,
    type_token: str,
    digits: str,
    note: str,
    taken: Optional[Set[Path]] = None,
) -> Path:
    """Return a destination Path that doesn't collide with an existing
    file — or with one already planned this run (`taken`) — by appending
    `_1`, `_2`, ... as needed. The result is added to `taken`."""
    n = 0
    while True:
        stem = build_canonical_stem(date, bank_token, type_token, digits, note, n)
        candidate = target_dir / f"{stem}.csv"
        if not candidate.exists() and (taken is None or candidate not in taken):
            if taken is not None:
                taken.add(candidate)
            return candidate
        n += 1


def _validate_body(bank_key: str, src: Path) -> None:
    """Header/format validation: the file body must match what the
    matched bank's parser expects. Catches "the bank changed their
    export format" and mis-routed files (e.g., a USAA-shaped CSV whose
    digits happened to suffix-match a BofA account)."""
    bank = BANKS[bank_key]
    if bank.validator:
        err = bank.validator(src)
        if err:
            raise IngestError(
                f"format validation failed for "
                f"{bank.bank_label} {bank.account_type_label}: {err}"
            )


def plan_ingest(
    src: Path,
    rows: List[Dict[str, str]],
    archive_dir: Path = ARCHIVE_DIR,
    taken: Optional[Set[Path]] = None,
) -> IngestPlan:
    """Match + validate one dropped CSV and compute its canonical
    archive destination. Raises IngestError (file stays in the root)
    on any failure. Moves nothing — the caller plans every file first
    and only then converts and archives. `taken` carries destinations
    already planned in this run, so two files planned before anything
    is moved can never be given the same archive name."""
    stem = src.stem

    # Already-canonical name: extract the parts directly instead of
    # treating the date prefix and existing note as content to
    # rebuild. This makes ingest idempotent — moving a file from the
    # archive back to the root and re-running won't stack date
    # prefixes or bank/type tokens.
    canon = parse_canonical(stem)
    if canon:
        date_part, bank_tok, type_tok, digits, existing_note = canon
        canonical_bank = resolve_bank(bank_tok)
        if canonical_bank is None:
            raise IngestError(f"canonical filename has unknown bank token '{bank_tok}'")
        canonical_type = resolve_account_type(type_tok)
        if canonical_type is None:
            raise IngestError(f"canonical filename has unknown type token '{type_tok}'")
        scoped = [
            r for r in rows
            if r.get("bank", "").lower() == canonical_bank.lower()
            and r.get("account_type", "").lower() == canonical_type.lower()
        ]
        matches = find_matching_rows(digits, scoped)
        if len(matches) != 1:
            raise IngestError(
                f"canonical filename digits '{digits}' did not match a "
                f"single {canonical_bank} {canonical_type} account in "
                f"accounts.ini ({len(matches)} matches)")
        row = matches[0]
        bank_key = bank_key_for(row, BANKS)
        if bank_key is None:
            raise IngestError(
                f"matched account but no parser registered for "
                f"{row.get('bank')}/{row.get('account_type')}")
        _validate_body(bank_key, src)
        dest = _find_unique_dest(
            archive_dir, date_part, bank_tok, type_tok, digits, existing_note or "", taken
        )
        return IngestPlan(src, dest, bank_key, qfx_account_id(row))

    row, matched_run, all_runs = _match_filename_to_row(stem, rows)
    if row is None:
        if not all_runs:
            # Filename gave us nothing usable at all (e.g. the bank
            # exports plain `transactions.csv`) — try matching the file
            # BODY against each account's bank schema instead. Digits
            # that exist but match nothing do NOT fall through to this:
            # they more likely mean an account missing from accounts.ini,
            # and content alone can't tell two accounts apart.
            row, content_key = _match_by_content(src, rows)
            if row is not None:
                bank = BANKS[content_key]
                type_token = PREFERRED_TYPE_TOKEN.get(bank.account_type_label)
                if not type_token:
                    raise IngestError(
                        f"no preferred token for account type "
                        f"{bank.account_type_label!r} in banks.py → "
                        f"PREFERRED_TYPE_TOKEN")
                date = datetime.fromtimestamp(src.stat().st_mtime).strftime("%Y%m%d")
                note = stem.strip()
                digits = row["account_number"][-4:]
                dest = _find_unique_dest(
                    archive_dir, date, bank.bank_token, type_token, digits, note, taken
                )
                return IngestPlan(src, dest, content_key, qfx_account_id(row))
            raise IngestError(
                f"no digit sequence of {MIN_SUFFIX_LEN}+ characters found "
                f"in filename, and the file contents did not match exactly "
                f"one account's bank format — add the account's last 4+ "
                f"digits to the filename"
            )
        raise IngestError(
            f"digit sequences {all_runs} did not uniquely match a "
            f"single Account Number in accounts.ini "
            f"(no match, or matches in multiple banks)"
        )

    bank_key = bank_key_for(row, BANKS)
    if bank_key is None:
        raise IngestError(
            f"matched account {row['account_number']} but no parser "
            f"is registered for {row.get('bank')!r} / "
            f"{row.get('account_type')!r} in banks.py")

    bank = BANKS[bank_key]
    _validate_body(bank_key, src)

    type_token = PREFERRED_TYPE_TOKEN.get(bank.account_type_label)
    if not type_token:
        raise IngestError(
            f"no preferred token for account type "
            f"{bank.account_type_label!r} in banks.py → "
            f"PREFERRED_TYPE_TOKEN")

    date = datetime.fromtimestamp(src.stat().st_mtime).strftime("%Y%m%d")
    # The bank's original filename is kept whole — nothing is parsed
    # out of it, even when it repeats the bank or the account number.
    note = stem.strip()
    dest = _find_unique_dest(
        archive_dir, date, bank.bank_token, type_token, matched_run, note, taken
    )
    return IngestPlan(src, dest, bank_key, qfx_account_id(row))


def rename_old_style_archive(archive_dir: Path = ARCHIVE_DIR) -> int:
    """One-time tidy: give archived CSVs still named in the pre-2026-12
    form (YYYYMMDD_<bank>_<type>_<digits>_(<note>).csv) the current
    "YYYYMMDD - <bank>_<type>_<last4>_(<note>).csv" name. Contents are
    untouched and nothing is overwritten. Returns the count renamed."""
    if not archive_dir.is_dir():
        return 0
    renamed = 0
    for p in sorted(archive_dir.iterdir()):
        if not (p.is_file() and p.suffix.lower() == ".csv"):
            continue
        m = _OLD_CANONICAL_RE.fullmatch(p.stem)
        if not m:
            continue
        date, bank, type_, digits, note = m.groups()
        p.rename(_find_unique_dest(archive_dir, date, bank, type_, digits, note or ""))
        renamed += 1
    return renamed
