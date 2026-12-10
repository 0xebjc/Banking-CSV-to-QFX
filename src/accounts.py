"""accounts.ini: source-of-truth lookup for account numbers and bank routing.

The file is a 3-column table, with an optional 4th column:

    Bank, Account Type, Account Number [, Previous Account Number]

Format auto-detection on the header line:
  - Comma in header        → comma-separated (CSV)
  - Else, tab in header    → tab-separated   (TSV)
  - Else                   → whitespace-aligned (split on 2+ spaces or any tabs)

In whitespace mode, multi-word values (e.g. "Bank of America", "Credit
Card") must be quoted with `"..."` since single spaces don't delimit
fields.

  Bank,Account Type,Account Number
  USAA,Savings,99988875678

  Bank<TAB>Account Type<TAB>Account Number
  USAA<TAB>Savings<TAB>99988875678

  Bank             Account Type     Account Number
  USAA             Savings          99988875678
  "Bank of America"  "Credit Card"  4111222233334444

Lines starting with `#` or `;` and blank lines are ignored.

Previous Account Number (optional, per row):
  For when the bank reissues an account under a new number (e.g. card
  theft). YNAB scopes duplicate detection to the account id inside the
  QFX, so changing the emitted ACCTID makes every transaction look new
  and re-imports the overlap as duplicates. When this column is set:

    - The QFX ACCTID is the PREVIOUS number (the identity YNAB already
      knows) — see qfx_account_id().
    - Filename digits match against EITHER column, so files named after
      the old or the new number both resolve to the row (and --rebuild
      keeps working on archived files named after the old number).

  Leave the column empty (or omit it) and the row behaves as before:
  the Account Number itself is emitted. If the account is ever reissued
  more than once, keep the ORIGINAL number here — the emitted id must
  stay stable across the account's whole history in YNAB.

Account-number matching:
  A user-supplied identifier (CLI -a, or trailing digits from a
  filename) is matched dynamically against the Account Number column
  (and the Previous Account Number column, when present):

    - Exact full-equality is always accepted.
    - Right-aligned suffix matching is accepted at length ≥ 4.
    - Anything shorter than 4 digits is rejected unless it equals a
      full Account Number exactly.

  No fuzzy / middle / left-aligned matching — only true suffix or
  full equality.

Collisions are runtime-only: if two accounts both end in the provided
suffix, the program reports both numbers and asks for a longer suffix
or the full Account Number. There is no per-row override, no shortcut
column, no `# shortcut_length` directive — the user just types more
digits when they hit a collision.
"""

from __future__ import annotations

import csv
import re
from io import StringIO
from pathlib import Path
from typing import Dict, List, Optional

from banks import resolve_account_type, resolve_bank


DEFAULT_PATH = Path("accounts.ini")
MIN_SUFFIX_LEN = 4
_NON_DIGIT_RE = re.compile(r"\D")

_HEADER_ALIASES = {
    "bank": "bank",
    "account type": "account_type",
    "account number": "account_number",
    "previous account number": "previous_account_number",
    "prev account number": "previous_account_number",
}
_WS_SPLIT_RE = re.compile(r"\s{2,}|\t+")
_QUOTED_RE = re.compile(r'^([\"\'])(.*)\1$')


def _strip_quotes(s: str) -> str:
    """Strip a single layer of matched ASCII quotes (for whitespace mode)."""
    s = s.strip()
    m = _QUOTED_RE.match(s)
    return m.group(2) if m else s


def _detect_delimiter(header_line: str) -> Optional[str]:
    """Return ',' if the header has commas, '\\t' if it has tabs, else None
    (signalling whitespace-aligned mode where 2+ spaces delimit)."""
    if "," in header_line:
        return ","
    if "\t" in header_line:
        return "\t"
    return None


def _split_whitespace_row(line: str) -> list[str]:
    """Split a whitespace-aligned row on 2+ consecutive spaces or any tabs.
    Quoted values keep their interior whitespace; quotes are stripped after."""
    fields: list[str] = []
    i = 0
    s = line.strip()
    while i < len(s):
        # skip a delimiter (2+ spaces or any tab run)
        m = re.match(r"\s{2,}|\t+", s[i:])
        if m:
            i += m.end()
            continue
        # quoted field
        if s[i] in ('"', "'"):
            quote = s[i]
            j = s.find(quote, i + 1)
            if j == -1:
                fields.append(s[i + 1:])
                break
            fields.append(s[i + 1:j])
            i = j + 1
            continue
        # bare field — read until next 2+ whitespace or tab or end
        m = re.search(r"\s{2,}|\t+|$", s[i:])
        end = i + (m.start() if m else len(s) - i)
        fields.append(s[i:end])
        i = end
    return fields


def _normalize_header(name: str) -> str:
    key = (name or "").strip().lower()
    return _HEADER_ALIASES.get(key, key)


def load_accounts(path: Path = DEFAULT_PATH) -> List[Dict[str, str]]:
    """Parse accounts.ini. Returns [] if the file is missing or empty."""
    if not path.is_file():
        return []

    cleaned: list[str] = []
    with path.open(encoding="utf-8-sig") as f:
        for line in f:
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or stripped.startswith(";"):
                continue
            cleaned.append(line)

    if not cleaned:
        return []

    delimiter = _detect_delimiter(cleaned[0])
    if delimiter is not None:
        reader = csv.reader(StringIO("".join(cleaned)), delimiter=delimiter)
        rows_raw = list(reader)
    else:
        rows_raw = [_split_whitespace_row(ln) for ln in cleaned]

    if not rows_raw:
        return []

    raw_header = rows_raw[0]
    header = [_normalize_header(c) for c in raw_header]

    rows: list[dict] = []
    for raw in rows_raw[1:]:
        if not raw or all(not (c or "").strip() for c in raw):
            continue
        row = {
            h: _strip_quotes((raw[i] if i < len(raw) else "").strip())
            for i, h in enumerate(header)
        }
        # Strip non-digit characters from the Account Number — users may
        # write `1234 5678 9012 3456` or `1234-5678-9012` for readability.
        # Filenames remain digits-only.
        raw_acct = row.get("account_number", "")
        row["account_number"] = _NON_DIGIT_RE.sub("", raw_acct)
        if not row["account_number"]:
            continue
        row["previous_account_number"] = _NON_DIGIT_RE.sub(
            "", row.get("previous_account_number", "")
        )
        # Canonicalize Bank + Account Type via the alias tables in banks.py
        # so abbreviated/lowercased values ("BofA", "credit-card") match.
        canonical_bank = resolve_bank(row.get("bank", ""))
        if canonical_bank:
            row["bank"] = canonical_bank
        canonical_type = resolve_account_type(row.get("account_type", ""))
        if canonical_type:
            row["account_type"] = canonical_type
        rows.append(row)
    return rows


def _describe_row(row: Dict[str, str]) -> str:
    num = row.get("account_number", "")
    tail = f"ending {num[-4:]}" if len(num) > 4 else num
    return f"{row.get('bank', '')!r}, {row.get('account_type', '')!r}, {tail}"


def validate_accounts(rows: List[Dict[str, str]], banks) -> List[str]:
    """Check the loaded accounts.ini rows for mistakes that would
    otherwise only surface as a file that mysteriously won't convert.
    Returns a list of plain-language problems (empty = all good)."""
    from banks import known_account_type_tokens  # local: keep imports light

    problems: List[str] = []
    owners: Dict[str, int] = {}
    for idx, row in enumerate(rows):
        desc = _describe_row(row)
        bank_ok = resolve_bank(row.get("bank", "")) is not None
        type_ok = resolve_account_type(row.get("account_type", "")) is not None
        if not bank_ok:
            known = ", ".join(sorted({b.bank_label for b in banks.values()}))
            problems.append(
                f"row ({desc}): bank name {row.get('bank', '')!r} is not "
                f"recognised — check the spelling. Supported: {known}"
            )
        if not type_ok:
            problems.append(
                f"row ({desc}): account type {row.get('account_type', '')!r} "
                f"is not recognised. Allowed: "
                f"{', '.join(known_account_type_tokens())}"
            )
        if bank_ok and type_ok and bank_key_for(row, banks) is None:
            problems.append(
                f"row ({desc}): there is no converter for "
                f"{row.get('bank')} {row.get('account_type')} accounts yet"
            )
        for label, num in (
            ("Account Number", row.get("account_number", "")),
            ("Previous Account Number", row.get("previous_account_number", "")),
        ):
            if not num:
                continue
            if len(num) < MIN_SUFFIX_LEN:
                problems.append(
                    f"row ({desc}): {label} '{num}' is too short — use at "
                    f"least the last {MIN_SUFFIX_LEN} digits"
                )
            if num in owners and owners[num] != idx:
                problems.append(
                    f"row ({desc}): {label} ending {num[-4:]} is also used "
                    f"by row ({_describe_row(rows[owners[num]])}) — each "
                    f"number may belong to only one row"
                )
            owners.setdefault(num, idx)
    return problems


def _matchable_numbers(row: Dict[str, str]) -> List[str]:
    """The account numbers a row can be identified by: the current
    Account Number, plus the Previous Account Number when set."""
    nums = [row.get("account_number", "")]
    prev = row.get("previous_account_number", "")
    if prev:
        nums.append(prev)
    return [n for n in nums if n]


def qfx_account_id(row: Dict[str, str]) -> str:
    """The ACCTID to write into the QFX for this row. Uses the Previous
    Account Number when set: after a bank reissues an account, YNAB only
    dedups correctly if the emitted account id never changes, so we keep
    emitting the number YNAB originally learned."""
    return row.get("previous_account_number") or row.get("account_number", "")


def find_matching_rows(
    provided: str, rows: List[Dict[str, str]]
) -> List[Dict[str, str]]:
    """Match `provided` against the Account Number column (and Previous
    Account Number, when a row has one). Returns the list of matching
    rows (zero, one, or many).

    Match rules:
      - Exact full equality always counts.
      - Suffix match (provided is the right-aligned tail of an Account
        Number) counts when len(provided) ≥ 4.
      - Anything below 4 digits only matches via exact full equality.
      - `provided` must be all digits; any non-digit input returns [].

    No fuzzy, middle-align, or left-align matching.
    """
    if not provided or not provided.isdigit():
        return []
    if len(provided) < MIN_SUFFIX_LEN:
        # Below the suffix floor: only exact full match counts.
        return [r for r in rows if provided in _matchable_numbers(r)]
    return [
        r for r in rows
        if any(n.endswith(provided) for n in _matchable_numbers(r))
    ]


def bank_key_for(row: Dict[str, str], banks) -> Optional[str]:
    """Return the BANKS registry key whose labels match this account row,
    or None if no registered bank matches."""
    bank = row.get("bank", "").strip().lower()
    acct_type = row.get("account_type", "").strip().lower()
    for key, b in banks.items():
        if (
            b.bank_label.strip().lower() == bank
            and b.account_type_label.strip().lower() == acct_type
        ):
            return key
    return None


def filter_rows_for_bank(
    rows: List[Dict[str, str]], bank_label: str, account_type_label: str
) -> List[Dict[str, str]]:
    bl = bank_label.strip().lower()
    at = account_type_label.strip().lower()
    return [
        r for r in rows
        if r.get("bank", "").strip().lower() == bl
        and r.get("account_type", "").strip().lower() == at
    ]
