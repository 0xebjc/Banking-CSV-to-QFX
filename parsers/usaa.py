"""USAA CSV parser — handles both checking and savings (identical CSV schema).

CSV columns: Date, Description, Original Description, Category, Amount, Status
- Date is YYYY-MM-DD.
- Status filter: only Posted rows are emitted; Pending rows are skipped.
- USAA's CSV has no transaction reference; FITID is a deterministic SHA-1 of
  date|amount|original_description, with a #N suffix for same-day duplicates so
  re-running on the same CSV yields identical FITIDs (YNAB dedup) but two truly
  identical-looking transactions on one day still get distinct IDs.
"""

from __future__ import annotations

import csv
from collections import defaultdict
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import List

from ofx import Transaction, stable_fitid


def _trntype(category: str, description: str, original: str, amount: Decimal) -> str:
    blob = " ".join([category, description, original]).upper()
    if "INTEREST" in blob:
        return "INT"
    if "DIVIDEND" in blob:
        return "DIV"
    if "TRANSFER" in blob or "XFER" in blob:
        return "XFER"
    if "FEE" in blob or "SRVCHG" in blob:
        return "FEE"
    if "ATM" in blob:
        return "ATM"
    if "CHECK #" in blob or "CHECK#" in blob or " CHECK " in f" {blob} ":
        return "CHECK"
    if "DEPOSIT" in blob:
        return "DEP"
    if "PAYROLL" in blob or "PAYCHECK" in blob:
        return "DIRECTDEP"
    return "CREDIT" if amount >= 0 else "DEBIT"


def parse(csv_path: Path) -> List[Transaction]:
    out: List[Transaction] = []
    skipped = 0
    same_day_seen: dict[tuple, int] = defaultdict(int)
    with csv_path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            status = (row.get("Status") or "").strip()
            if status and status.lower() != "posted":
                skipped += 1
                continue
            date_str = (row.get("Date") or "").strip()
            if not date_str:
                skipped += 1
                continue
            try:
                dt = datetime.strptime(date_str, "%Y-%m-%d")
            except ValueError:
                skipped += 1
                continue
            try:
                amount = Decimal((row.get("Amount") or "0").strip())
            except InvalidOperation:
                skipped += 1
                continue

            description = (row.get("Description") or "").strip()
            original = (row.get("Original Description") or "").strip()
            category = (row.get("Category") or "").strip()

            key = (date_str, str(amount), original or description)
            same_day_seen[key] += 1
            seq = same_day_seen[key]
            fitid_parts = [date_str, str(amount), original or description]
            if seq > 1:
                fitid_parts.append(f"#{seq}")
            fitid = stable_fitid(*fitid_parts)

            out.append(
                Transaction(
                    date_posted=dt,
                    amount=amount,
                    fitid=fitid,
                    name=description or original,
                    memo=original if original and original != description else "",
                    trntype=_trntype(category, description, original, amount),
                )
            )
    if skipped:
        print(f"[usaa] Skipped {skipped} non-posted or unparseable rows")
    return out
