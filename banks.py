"""Bank registry — maps a CLI key to its parser, FI metadata, and conventional
csv_sources / qfx_converted_output subdirectory.

Directory convention: csv_sources/<bank>/<prefix>_<type-token>_<digits>.csv
                  →  qfx_converted_output/<bank>/<same-stem>.qfx

A bank's directory is shared across its account types; the type token in
each filename (`ca`/`sa`/`cc`/etc., see ACCOUNT_TYPE_ALIASES below) tells
the converter which BANKS entry — and therefore which parser — applies.

NOTE on parsers across account types of the same bank: do not assume
different account types from the same bank share a CSV format. Each Bank
entry has its own `parser` field so they can diverge. When adding a new
account type, default to writing a new parser; only point at an existing
parser after manually verifying the CSV schemas match.

To add a bank:
  1. Write parsers/<your_bank>.py exposing `parse(csv_path: Path) -> list[Transaction]`.
  2. Add a Bank entry below with display name, parser, AccountInfo defaults, and csv_dir.
  3. Add filename-token aliases for the account type in ACCOUNT_TYPE_ALIASES if
     it's a type not already covered.
  4. Create matching csv_sources/<csv_dir>/ and qfx_converted_output/<csv_dir>/
     directories (each with a .gitkeep so the layout is preserved in git).

FI ORG/FID values are sourced from public OFX directories (e.g. ofxhome.com).
ABA routing numbers (BANKID) are public. These defaults are best-effort — what
matters most for YNAB dedup across imports is that you use a CONSISTENT acct_id.
You can override any of these per-run with --bankid / --org / --fid.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional

from ofx import AccountInfo, Transaction
from parsers import bofa_credit, usaa, usbank

ParserFn = Callable[[Path], List[Transaction]]
ValidatorFn = Callable[[Path], Optional[str]]


# ---------------------------------------------------------------------------
# Account-type aliases — filename tokens that resolve to a canonical
# "Account Type" label (matching the labels in accounts.ini and BANKS).
#
# Keys are lowercased and use hyphens, never underscores or spaces. The
# resolver below normalises an incoming token before lookup, so the user
# can write `Checking_Account`, `checking-account`, or `CHECKING` in their
# filename and they all resolve identically.
#
# Add an alias here when introducing a new account type. Multiple aliases
# may map to the same canonical label.
# ---------------------------------------------------------------------------
ACCOUNT_TYPE_ALIASES: dict[str, str] = {
    # Checking
    "ca": "Checking",
    "chk": "Checking",
    "checking": "Checking",
    "checking-account": "Checking",
    # Savings
    "sa": "Savings",
    "sav": "Savings",
    "savings": "Savings",
    "savings-account": "Savings",
    # Credit Card
    "cc": "Credit Card",
    "credit-card": "Credit Card",
    "creditcard": "Credit Card",
    # Money Market
    "mm": "Money Market",
    "money-market": "Money Market",
    # Credit Line / HELOC
    "cl": "Credit Line",
    "credit-line": "Credit Line",
    # CD / time deposit
    "cd": "CD",
    # Loans
    "ln": "Loan",
    "loan": "Loan",
    "mtg": "Mortgage",
    "mortgage": "Mortgage",
    # Investment / retirement / health
    "inv": "Investment",
    "investment": "Investment",
    "ira": "IRA",
    "hsa": "HSA",
    "401k": "401(k)",
}


def _normalize_alias_key(token: str) -> str:
    """Common normalisation for alias-table lookups: strip, lowercase, then
    collapse any run of whitespace or underscores into a single hyphen so
    "Credit Card", "credit_card", and "credit-card" all hash the same."""
    return re.sub(r"[\s_]+", "-", token.strip().lower())


def resolve_account_type(token: str) -> Optional[str]:
    """Map a filename type-token (or accounts.ini "Account Type" value) to
    its canonical Account Type label. Returns None for unknown tokens."""
    if not token:
        return None
    return ACCOUNT_TYPE_ALIASES.get(_normalize_alias_key(token))


def known_account_type_tokens() -> list[str]:
    """Sorted list of recognised filename tokens, for error-message display."""
    return sorted(ACCOUNT_TYPE_ALIASES.keys())


# ---------------------------------------------------------------------------
# Preferred short token per canonical Account Type — used by the ingest
# pipeline (intake.py) when renaming a downloaded CSV into the canonical
# YYYYMMDD_<token>_<digits>_(<note>).csv form. Many aliases may map to the
# same canonical type; this picks the one to use for output filenames.
# ---------------------------------------------------------------------------
PREFERRED_TYPE_TOKEN: dict[str, str] = {
    "Checking":       "ca",
    "Savings":        "sa",
    "Credit Card":    "cc",
    "Money Market":   "mm",
    "Credit Line":    "cl",
    "CD":             "cd",
    "Loan":           "ln",
    "Mortgage":       "mtg",
    "Investment":     "inv",
    "IRA":            "ira",
    "HSA":            "hsa",
    "401(k)":         "401k",
}


# ---------------------------------------------------------------------------
# Bank aliases — short names and abbreviations that resolve to the canonical
# bank label in accounts.ini's "Bank" column. Matching is case-insensitive
# and lenient about spaces/underscores/hyphens.
# ---------------------------------------------------------------------------
BANK_ALIASES: dict[str, str] = {
    # Bank of America. All keys are pre-normalised: lowercase with
    # whitespace and underscores collapsed to single hyphens.
    "bank-of-america":           "Bank of America",
    "bofa":                      "Bank of America",
    "boa":                       "Bank of America",
    "bac":                       "Bank of America",
    # USAA
    "usaa":                            "USAA",
    "usaa-fsb":                        "USAA",
    "usaafsb":                         "USAA",
    "usaa-federal-savings-bank":       "USAA",
    # U.S. Bank — periods aren't normalised, so include both forms
    "usbank":                          "USBank",
    "us-bank":                         "USBank",
    "usb":                             "USBank",
    "u.s.-bank":                       "USBank",   # canonical "U.S. Bank" → here
    "u.s.bank":                        "USBank",
}


def resolve_bank(token: str) -> Optional[str]:
    """Map a bank name (full or abbreviated, any case) to its canonical
    label as registered in BANKS. Returns None for unknown banks."""
    if not token:
        return None
    return BANK_ALIASES.get(_normalize_alias_key(token))


@dataclass(frozen=True)
class Bank:
    display_name: str
    parser: ParserFn
    defaults: AccountInfo
    csv_dir: str             # subdirectory name under csv_sources/ and qfx_converted_output/
    bank_label: str          # matches the "Bank" column in accounts.ini
    account_type_label: str  # matches the "Account Type" column in accounts.ini
    validator: Optional[ValidatorFn] = None  # header-schema check; None = no validation


BANKS: dict[str, Bank] = {
    "bofa-credit": Bank(
        display_name="Bank of America credit card",
        parser=bofa_credit.parse,
        validator=bofa_credit.validate,
        defaults=AccountInfo(
            acct_type="CREDITCARD",
            acct_id="",
            org="B1",
            fid="6812",
            intu_bid="6812",
        ),
        csv_dir="bofa",
        bank_label="Bank of America",
        account_type_label="Credit Card",
    ),
    "usaa-savings": Bank(
        display_name="USAA savings",
        parser=usaa.parse,
        validator=usaa.validate,
        defaults=AccountInfo(
            acct_type="BANK",
            acct_id="",
            bank_id="314074269",
            bank_acct_type="SAVINGS",
            org="USAA Federal Savings Bank",
            fid="24591",
            intu_bid="67811",
        ),
        csv_dir="usaa",
        bank_label="USAA",
        account_type_label="Savings",
    ),
    "usaa-checking": Bank(
        display_name="USAA checking",
        parser=usaa.parse,
        validator=usaa.validate,
        defaults=AccountInfo(
            acct_type="BANK",
            acct_id="",
            bank_id="314074269",
            bank_acct_type="CHECKING",
            org="USAA Federal Savings Bank",
            fid="24591",
            intu_bid="67811",
        ),
        csv_dir="usaa",
        bank_label="USAA",
        account_type_label="Checking",
    ),
    "usbank-checking": Bank(
        display_name="U.S. Bank checking",
        parser=usbank.parse,
        validator=usbank.validate,
        defaults=AccountInfo(
            acct_type="BANK",
            acct_id="",
            bank_id="091000022",        # U.S. Bank primary ABA
            bank_acct_type="CHECKING",
            org="U.S. Bank",            # matches what the bank's own QFX emits
            fid="1402",
            intu_bid="1402",
        ),
        csv_dir="usbank",
        bank_label="USBank",
        account_type_label="Checking",
    ),
}
