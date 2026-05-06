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
from typing import List

from ofx import Transaction, stable_fitid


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
