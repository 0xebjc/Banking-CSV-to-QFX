"""Optional accounts.ini lookup — translates short identifiers to full account numbers.

The user keeps a (gitignored) csv_sources/accounts.ini whose rows look like:

    Bank,Account Type,Account Number,Last 4 of Account Number
    Bank of America,Credit Card,4111111111111234,1234
    USAA,Savings,9988776655,6655

When the CLI receives `-a 1234` (or `-f` extracts 1234 from the filename),
resolve_acctid() finds the matching row scoped to (bank_label, account_type_label)
and returns the full account number. Bare full-number matches are also accepted.
If accounts.ini is missing, empty, or has no match, the original value is
returned unchanged.

Last-4 collisions inside the same bank+account_type are an error — the user
must pass the full number to disambiguate.
"""

from __future__ import annotations

import csv
from io import StringIO
from pathlib import Path
from typing import List, Optional


DEFAULT_PATH = Path("csv_sources/accounts.ini")

_HEADER_ALIASES = {
    "bank": "bank",
    "account type": "account_type",
    "account number": "account_number",
    "last 4 of account number": "last_4",
    "last 4": "last_4",
    "last4": "last_4",
}


def _normalize_header(name: str) -> str:
    key = (name or "").strip().lower()
    return _HEADER_ALIASES.get(key, key)


def load_accounts(path: Path = DEFAULT_PATH) -> List[dict]:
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

    reader = csv.reader(StringIO("".join(cleaned)))
    raw_header = next(reader, None)
    if not raw_header:
        return []
    header = [_normalize_header(c) for c in raw_header]

    rows: list[dict] = []
    for raw in reader:
        if not raw or all(not c.strip() for c in raw):
            continue
        row = {h: (raw[i].strip() if i < len(raw) else "") for i, h in enumerate(header)}
        if not row.get("account_number"):
            continue
        if not row.get("last_4"):
            row["last_4"] = row["account_number"][-4:]
        rows.append(row)
    return rows


def resolve_acctid(
    provided: str,
    bank_label: str,
    account_type_label: str,
    accounts_path: Path = DEFAULT_PATH,
    rows: Optional[List[dict]] = None,
) -> str:
    """Translate `provided` (could be a full number or a last-4) into a full
    account number using the entries in accounts.ini.

    Returns `provided` unchanged when accounts.ini is absent or has no match.
    Raises SystemExit on last-4 collisions inside the same bank+account_type.
    """
    if rows is None:
        rows = load_accounts(accounts_path)
    if not rows:
        return provided

    bank_l = bank_label.strip().lower()
    type_l = account_type_label.strip().lower()
    matching = [
        r for r in rows
        if r.get("bank", "").strip().lower() == bank_l
        and r.get("account_type", "").strip().lower() == type_l
    ]
    if not matching:
        return provided

    full_hits = [r for r in matching if r.get("account_number") == provided]
    if full_hits:
        return full_hits[0]["account_number"]

    last4_hits = [r for r in matching if r.get("last_4") == provided]
    if len(last4_hits) > 1:
        nums = ", ".join(r["account_number"] for r in last4_hits)
        raise SystemExit(
            f"accounts.ini: '{provided}' matches multiple {bank_label} {account_type_label} "
            f"accounts ({nums}). Pass the full account number with -a to disambiguate."
        )
    if len(last4_hits) == 1:
        return last4_hits[0]["account_number"]

    return provided
