"""U.S. Bank checking-account CSV parser.

CSV columns: Date, Transaction, Name, Memo, Amount

  - Date is YYYY-MM-DD.
  - Transaction is "CREDIT" / "DEBIT" / a numeric check number.
  - Name is the payee for CREDIT/DEBIT rows; for CHECK rows it's
    literally "CHECK" and the actual check number lives in Transaction.
  - Memo is always the boilerplate "Download from usbank.com." which we
    strip before writing the QFX.
  - Amount is signed (negative for debits / outflows).

US Bank's CSV does not include a unique reference number, so FITID is a
deterministic SHA-1 of date + amount + transaction + name (with a #N
suffix for same-day duplicates). Re-importing the same CSV produces
the same FITIDs → YNAB / Quicken dedup.

A row with an unreadable date or amount fails the whole file (ParseError)
rather than being dropped.
"""

from __future__ import annotations

import csv
from collections import defaultdict
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import List, Optional

from ofx import Transaction, raise_if_bad_rows, stable_fitid


EXPECTED_HEADERS = ["Date", "Transaction", "Name", "Memo", "Amount"]
_BOILERPLATE_MEMO = "Download from usbank.com."


def validate(csv_path: Path) -> Optional[str]:
    """Header-schema validator. Returns None on match, else an error string."""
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
    problems: List[str] = []
    same_day_seen: dict[tuple, int] = defaultdict(int)
    with csv_path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            line = reader.line_num
            date_str = (row.get("Date") or "").strip()
            raw_amount = (row.get("Amount") or "").strip()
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

            transaction = (row.get("Transaction") or "").strip()
            name = (row.get("Name") or "").strip()
            memo = (row.get("Memo") or "").strip()
            if memo == _BOILERPLATE_MEMO:
                memo = ""

            # Numeric Transaction = check number; otherwise it's a
            # textual TRNTYPE the bank already gave us (CREDIT / DEBIT).
            # For check rows we keep NAME as the CSV said it ("CHECK") —
            # the <CHECKNUM> tag already conveys the number, so appending
            # "#9876" to NAME is redundant and diverges from how the bank
            # writes its own QFX.
            if transaction.isdigit():
                trntype = "CHECK"
                check_num = transaction
            else:
                trntype = transaction.upper() or ("CREDIT" if amount >= 0 else "DEBIT")
                check_num = ""

            key = (date_str, str(amount), transaction, name)
            same_day_seen[key] += 1
            seq = same_day_seen[key]
            fitid_parts = [date_str, str(amount), transaction, name]
            if seq > 1:
                fitid_parts.append(f"#{seq}")
            fitid = stable_fitid(*fitid_parts)

            out.append(
                Transaction(
                    date_posted=dt,
                    amount=amount,
                    fitid=fitid,
                    name=name,
                    memo=memo,
                    trntype=trntype,
                    check_num=check_num,
                )
            )
    raise_if_bad_rows("usbank", problems)
    return out
