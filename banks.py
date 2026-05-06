"""Bank registry — maps a CLI key to its parser, FI metadata, and conventional
csv_sources / qfx_converted_output subdirectory.

Directory convention: csv_sources/<bank>/<account_type>/foo.csv
                  →  qfx_converted_output/<bank>/<account_type>/foo.qfx

To add a bank:
  1. Write parsers/<your_bank>.py exposing `parse(csv_path: Path) -> list[Transaction]`.
  2. Add a Bank entry below with display name, parser, AccountInfo defaults, and csv_dir.
  3. Create matching csv_sources/<csv_dir>/ and qfx_converted_output/<csv_dir>/
     directories (each with a .gitkeep so the layout is preserved in git).

FI ORG/FID values are sourced from public OFX directories (e.g. ofxhome.com).
ABA routing numbers (BANKID) are public. These defaults are best-effort — what
matters most for YNAB dedup across imports is that you use a CONSISTENT acct_id.
You can override any of these per-run with --bankid / --org / --fid.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List

from ofx import AccountInfo, Transaction
from parsers import bofa_credit, usaa

ParserFn = Callable[[Path], List[Transaction]]


@dataclass(frozen=True)
class Bank:
    display_name: str
    parser: ParserFn
    defaults: AccountInfo
    csv_dir: str  # subdirectory name under csv_sources/ and qfx_converted_output/
    bank_label: str         # matches the "Bank" column in accounts.ini
    account_type_label: str  # matches the "Account Type" column in accounts.ini


BANKS: dict[str, Bank] = {
    "bofa-credit": Bank(
        display_name="Bank of America credit card",
        parser=bofa_credit.parse,
        defaults=AccountInfo(
            acct_type="CREDITCARD",
            acct_id="",
            org="B1",
            fid="6812",
            intu_bid="6812",
        ),
        csv_dir="bofa/credit_card",
        bank_label="Bank of America",
        account_type_label="Credit Card",
    ),
    "usaa-savings": Bank(
        display_name="USAA savings",
        parser=usaa.parse,
        defaults=AccountInfo(
            acct_type="BANK",
            acct_id="",
            bank_id="314074269",
            bank_acct_type="SAVINGS",
            org="USAA Federal Savings Bank",
            fid="24591",
            intu_bid="67811",
        ),
        csv_dir="usaa/savings",
        bank_label="USAA",
        account_type_label="Savings",
    ),
    "usaa-checking": Bank(
        display_name="USAA checking",
        parser=usaa.parse,
        defaults=AccountInfo(
            acct_type="BANK",
            acct_id="",
            bank_id="314074269",
            bank_acct_type="CHECKING",
            org="USAA Federal Savings Bank",
            fid="24591",
            intu_bid="67811",
        ),
        csv_dir="usaa/checking",
        bank_label="USAA",
        account_type_label="Checking",
    ),
}
