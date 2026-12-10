"""USAA CSV parser — currently shared by checking and savings.

Both account types' BANKS entries point at this `parse` function because we
manually verified that USAA exports the IDENTICAL CSV schema for both. Do
NOT extrapolate this to other banks or to other USAA account types: when a
new account type is added (USAA credit card, USAA brokerage, etc.), default
to writing a new parser file and verifying the format against a real export
before pointing at this one.

CSV columns: Date, Description, Original Description, Category, Amount, Status
- Date is YYYY-MM-DD.
- Status filter: only Posted rows are emitted; Pending rows are skipped and
  listed in the run output.
- A posted row with an unreadable date or amount fails the whole file
  (ParseError) rather than being dropped.
- USAA's CSV has no transaction reference; FITID is a deterministic SHA-1 of
  date|amount|original_description, with a #N suffix for same-day duplicates so
  re-running on the same CSV yields identical FITIDs (YNAB dedup) but two truly
  identical-looking transactions on one day still get distinct IDs.
"""

from __future__ import annotations

import csv
import re
from collections import defaultdict
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import List, Optional

from ofx import Transaction, raise_if_bad_rows, report_pending, stable_fitid


# Matches "CHECK # 0000001234", "CHECK#1234", "Check # 0009876" etc.
# Group 1 captures the digits with any leading zeros stripped.
_CHECK_NUM_RE = re.compile(r"CHECK\s*#\s*0*(\d+)", re.IGNORECASE)


def _extract_check_num(category: str, description: str, original: str) -> str:
    """If any of the row's descriptive fields contains a check number,
    return it (without leading zeros). Empty string when no check number
    is recognisable."""
    for field in (original, description, category):
        if not field:
            continue
        m = _CHECK_NUM_RE.search(field)
        if m:
            return m.group(1)
    return ""


EXPECTED_HEADERS = [
    "Date", "Description", "Original Description",
    "Category", "Amount", "Status",
]


def validate(csv_path: Path) -> Optional[str]:
    """Header-schema validator. See parsers/bofa_credit.py for rationale."""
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
    pending: List[str] = []
    problems: List[str] = []
    same_day_seen: dict[tuple, int] = defaultdict(int)
    with csv_path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            line = reader.line_num
            status = (row.get("Status") or "").strip()
            date_str = (row.get("Date") or "").strip()
            raw_amount = (row.get("Amount") or "").strip()
            description = (row.get("Description") or "").strip()
            original = (row.get("Original Description") or "").strip()
            category = (row.get("Category") or "").strip()
            if status and status.lower() != "posted":
                pending.append(
                    f"{date_str}  {description or original}  {raw_amount}".strip()
                )
                continue
            try:
                dt = datetime.strptime(date_str, "%Y-%m-%d")
            except ValueError:
                problems.append(f"line {line}: date '{date_str}' is not YYYY-MM-DD")
                continue
            try:
                amount = Decimal(raw_amount or "0")
            except InvalidOperation:
                problems.append(f"line {line}: amount '{raw_amount}' is not a plain number")
                continue

            key = (date_str, str(amount), original or description)
            same_day_seen[key] += 1
            seq = same_day_seen[key]
            fitid_parts = [date_str, str(amount), original or description]
            if seq > 1:
                fitid_parts.append(f"#{seq}")
            fitid = stable_fitid(*fitid_parts)

            trntype = _trntype(category, description, original, amount)
            check_num = _extract_check_num(category, description, original) if trntype == "CHECK" else ""

            out.append(
                Transaction(
                    date_posted=dt,
                    amount=amount,
                    fitid=fitid,
                    name=description or original,
                    memo=original if original and original != description else "",
                    trntype=trntype,
                    check_num=check_num,
                )
            )
    raise_if_bad_rows("usaa", problems)
    report_pending("usaa", pending)
    return out
