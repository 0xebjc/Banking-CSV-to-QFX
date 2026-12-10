"""Bank of America credit card CSV parser.

CSV columns: Posted Date, Reference Number, Payee, Address, Amount
- Posted Date is MM/DD/YYYY; empty for pending/temp transactions (skipped
  and listed in the run output).
- Reference Number is unique per posted transaction → ideal FITID. A posted
  row without one gets a deterministic hash of date|payee|amount, with a #N
  suffix for same-day look-alikes (same scheme as the USAA parser).
- A row with an unreadable date or amount fails the whole file (ParseError).
- Amount sign matches YNAB's CC convention (negative = purchase, positive = payment/refund).
"""

from __future__ import annotations

import csv
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import List, Optional

from collections import defaultdict

from ofx import Transaction, raise_if_bad_rows, report_pending, stable_fitid


EXPECTED_HEADERS = ["Posted Date", "Reference Number", "Payee", "Address", "Amount"]


def validate(csv_path: Path) -> Optional[str]:
    """Header-schema validator. Returns None if the first row matches the
    expected column list exactly (case-insensitive, whitespace-trimmed),
    or a descriptive error string otherwise.

    Used by ingest (refuses to move files that don't match) and by the
    converter (refuses to parse files that don't match), so that a bank
    silently changing its CSV format produces a clear error instead of
    a garbage QFX.
    """
    try:
        with csv_path.open(encoding="utf-8-sig", newline="") as f:
            reader = csv.reader(f)
            header = next(reader, None)
    except (OSError, csv.Error, UnicodeDecodeError) as e:
        return f"could not read file as CSV: {e}"
    if header is None:
        return "file is empty (no header)"
    actual = [c.strip() for c in header]
    if [c.lower() for c in actual] != [c.lower() for c in EXPECTED_HEADERS]:
        return (
            f"unexpected CSV header — got {actual}, "
            f"expected {EXPECTED_HEADERS}"
        )
    return None


def parse(csv_path: Path) -> List[Transaction]:
    out: List[Transaction] = []
    pending: List[str] = []
    problems: List[str] = []
    no_ref_seen: dict[tuple, int] = defaultdict(int)
    with csv_path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            line = reader.line_num
            posted = (row.get("Posted Date") or "").strip()
            payee = (row.get("Payee") or "").strip()
            raw_amount = (row.get("Amount") or "").strip()
            if not posted:
                pending.append(f"{payee}  {raw_amount}".strip())
                continue
            try:
                dt = datetime.strptime(posted, "%m/%d/%Y")
            except ValueError:
                problems.append(f"line {line}: date '{posted}' is not MM/DD/YYYY")
                continue
            try:
                amount = Decimal(raw_amount or "0")
            except InvalidOperation:
                problems.append(f"line {line}: amount '{raw_amount}' is not a plain number")
                continue

            ref = (row.get("Reference Number") or "").strip()
            address = (row.get("Address") or "").strip()

            if not ref or ref.upper() == "TEMPRET":
                key = (posted, payee, str(amount))
                no_ref_seen[key] += 1
                parts = [posted, payee, str(amount)]
                if no_ref_seen[key] > 1:
                    parts.append(f"#{no_ref_seen[key]}")
                ref = stable_fitid(*parts)

            out.append(
                Transaction(
                    date_posted=dt,
                    amount=amount,
                    fitid=ref,
                    name=payee,
                    memo=address,
                )
            )
    raise_if_bad_rows("bofa-credit", problems)
    report_pending("bofa-credit", pending)
    return out
