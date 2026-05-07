"""Bank of America credit card CSV parser.

CSV columns: Posted Date, Reference Number, Payee, Address, Amount
- Posted Date is MM/DD/YYYY; empty for pending/temp transactions (skipped).
- Reference Number is unique per posted transaction → ideal FITID.
- Amount sign matches YNAB's CC convention (negative = purchase, positive = payment/refund).
"""

from __future__ import annotations

import csv
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import List, Optional

from ofx import Transaction, stable_fitid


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
    skipped = 0
    with csv_path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            posted = (row.get("Posted Date") or "").strip()
            if not posted:
                skipped += 1
                continue
            try:
                dt = datetime.strptime(posted, "%m/%d/%Y")
            except ValueError:
                skipped += 1
                continue
            try:
                amount = Decimal((row.get("Amount") or "0").strip())
            except InvalidOperation:
                skipped += 1
                continue

            ref = (row.get("Reference Number") or "").strip()
            payee = (row.get("Payee") or "").strip()
            address = (row.get("Address") or "").strip()

            if not ref or ref.upper() == "TEMPRET":
                ref = stable_fitid(posted, payee, str(amount))

            out.append(
                Transaction(
                    date_posted=dt,
                    amount=amount,
                    fitid=ref,
                    name=payee,
                    memo=address,
                )
            )
    if skipped:
        print(f"[bofa-credit] Skipped {skipped} pending or unparseable rows")
    return out
