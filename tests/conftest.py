"""Shared pytest fixtures for the csv_to_qfx test suite.

Test data is kept as Python string literals here rather than on-disk fixture
files so:
  - The repo's .gitignore (which blocks *.csv globally) doesn't need exceptions.
  - There's zero risk of accidentally committing real account data.
  - Each test gets a fresh, isolated workspace via tmp_path.

Account numbers and reference numbers below are obviously synthetic
(repeating digits, "TEST" payees) — never use real values in fixtures.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

# Make the project root importable for `import convert`, `import accounts`, etc.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


# --- Synthetic CSV bodies ----------------------------------------------------

BOFA_CSV = """\
Posted Date,Reference Number,Payee,Address,Amount
01/05/2026,REF000000000000000001,"TEST MERCHANT A","ANYTOWN AS",-12.34
01/04/2026,REF000000000000000002,"TEST MERCHANT B","ANYTOWN AS",-56.78
,TEMPRET,"PENDING RETURN ITEM","ANYTOWN AS",100.00
01/03/2026,REF000000000000000003,"TEST PAYMENT","ANYTOWN AS",1000.00
"""

USAA_SAVINGS_CSV = """\
Date,Description,Original Description,Category,Amount,Status
2026-02-04,"Interest Paid","INTEREST PAID",Interest Income,1.23,Posted
2026-02-03,"Acme Transfer","ACME FUNDS TRANSFER CR",Transfer,500.00,Posted
2026-02-02,"Pending Item","PENDING ROW",Pending,99.00,Pending
"""

USAA_CHECKING_CSV = """\
Date,Description,Original Description,Category,Amount,Status
2026-03-04,"Test Payroll","TEST PAYROLL",Paycheck,2000.00,Posted
2026-03-03,"Test Grocery","TEST GROCERY MART",Groceries,-45.67,Posted
2026-03-03,"Test Grocery","TEST GROCERY MART",Groceries,-45.67,Posted
2026-03-02,"Test Check","CHECK # 0000001234",Check,-100.00,Posted
"""

# Two distinct USAA Savings rows on the same date with the same amount and
# description — used to verify the same-day FITID disambiguator (#N suffix).
USAA_SAVINGS_SAMEDAY_CSV = """\
Date,Description,Original Description,Category,Amount,Status
2026-02-15,"Same-Day Item","SAMEDAY",Other,10.00,Posted
2026-02-15,"Same-Day Item","SAMEDAY",Other,10.00,Posted
"""

USBANK_CSV = '''"Date","Transaction","Name","Memo","Amount"
"2026-04-30","CREDIT","TEST DEPOSIT NAME","Download from usbank.com.","100.00"
"2026-05-01","DEBIT","TEST DEBIT","Download from usbank.com.","-50.00"
"2026-05-04","9876","CHECK","Download from usbank.com.","-200.00"
"2026-05-05","CREDIT","INTEREST PAYMENT","Download from usbank.com.","0.42"
'''


ACCOUNTS_INI = """\
# test fixture
Bank,Account Type,Account Number
Bank of America,Credit Card,4000111122221234
USAA,Savings,99988875678
USAA,Checking,55544439999
USBank,Checking,33334444559876
"""


# --- Fixtures ----------------------------------------------------------------

@pytest.fixture
def workspace(tmp_path, monkeypatch):
    """Set up an isolated tmp dir laid out like the project's csv_sources/
    layout, with a populated accounts.ini, then chdir into it. Tests can call
    convert.main(...) directly and the relative paths Just Work.

    Files follow the <prefix>_<type-token>_<digits>.csv convention.
    """
    src = tmp_path / "csv_sources"
    (src / "bofa").mkdir(parents=True)
    (src / "usaa").mkdir(parents=True)
    (src / "bofa/20260105_cc_1234.csv").write_text(BOFA_CSV)
    (src / "usaa/20260205_sa_5678.csv").write_text(USAA_SAVINGS_CSV)
    (src / "usaa/20260305_ca_9999.csv").write_text(USAA_CHECKING_CSV)
    (tmp_path / "accounts.ini").write_text(ACCOUNTS_INI)
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.fixture
def empty_workspace(tmp_path, monkeypatch):
    """Same shape as `workspace` but with NO accounts.ini and NO CSVs —
    used for "missing setup" error-path tests."""
    src = tmp_path / "csv_sources"
    (src / "bofa").mkdir(parents=True)
    (src / "usaa").mkdir(parents=True)
    monkeypatch.chdir(tmp_path)
    return tmp_path
