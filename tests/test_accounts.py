"""Tests for accounts.py: ini parsing (CSV / TSV / whitespace),
dynamic suffix matching, and bank registry lookup."""

from __future__ import annotations

import pytest

from accounts import (
    MIN_SUFFIX_LEN,
    bank_key_for,
    filter_rows_for_bank,
    find_matching_rows,
    load_accounts,
    qfx_account_id,
)
from banks import BANKS


def _write_ini(tmp_path, body):
    p = tmp_path / "accounts.ini"
    p.write_text(body)
    return p


# --- file parsing ------------------------------------------------------------

def test_load_skips_comments_and_blank_lines(tmp_path):
    ini = _write_ini(tmp_path, """\
# header comment
; another comment

Bank,Account Type,Account Number

Bank of America,Credit Card,4000111122221234
# inline comment row
USAA,Savings,99988875678
""")
    rows = load_accounts(ini)
    assert len(rows) == 2
    assert rows[0]["bank"] == "Bank of America"
    assert rows[1]["bank"] == "USAA"


def test_load_returns_empty_when_file_missing(tmp_path):
    assert load_accounts(tmp_path / "nope.ini") == []


def test_load_skips_rows_without_account_number(tmp_path):
    ini = _write_ini(tmp_path, """\
Bank,Account Type,Account Number
USAA,Savings,
USAA,Checking,12345678
""")
    rows = load_accounts(ini)
    assert len(rows) == 1
    assert rows[0]["account_number"] == "12345678"


def test_load_three_column_form(tmp_path):
    ini = _write_ini(tmp_path, """\
Bank,Account Type,Account Number
USAA,Savings,99988875678
USAA,Checking,55544439999
Bank of America,Credit Card,4111222233334444
""")
    rows = load_accounts(ini)
    assert len(rows) == 3
    assert rows[0]["account_number"] == "99988875678"
    assert rows[2]["bank"] == "Bank of America"


def test_load_strips_non_digit_chars_from_account_number(tmp_path):
    """Account Number column tolerates spaces, dashes, parens, etc. for
    readability — they're stripped before any matching."""
    ini = _write_ini(tmp_path, """\
Bank,Account Type,Account Number
Bank of America,Credit Card,4111 2222 3333 4444
USAA,Savings,9988-7766-55
USAA,Checking,(123) 456-7890
""")
    rows = load_accounts(ini)
    assert rows[0]["account_number"] == "4111222233334444"
    assert rows[1]["account_number"] == "9988776655"
    assert rows[2]["account_number"] == "1234567890"


def test_load_strips_non_digits_in_whitespace_aligned_form(tmp_path):
    """The most common format the user is likely to use: visually aligned
    columns with single spaces inside credit-card numbers."""
    ini = _write_ini(tmp_path, """\
Bank        Account Type        Account Number
BofA        Credit Card         4111 2222 3333 4444
USAA        Savings             9988776655
""")
    rows = load_accounts(ini)
    assert rows[0]["account_number"] == "4111222233334444"
    assert rows[0]["bank"] == "Bank of America"  # also aliased
    assert rows[1]["account_number"] == "9988776655"


def test_load_canonicalizes_bank_alias(tmp_path):
    """`BofA`, `BoA`, `bank-of-america` all resolve to canonical
    `Bank of America` after load."""
    ini = _write_ini(tmp_path, """\
Bank,Account Type,Account Number
BofA,Credit Card,4111222233334444
""")
    rows = load_accounts(ini)
    assert rows[0]["bank"] == "Bank of America"


def test_load_canonicalizes_account_type_alias(tmp_path):
    """`credit-card`, `cc`, `creditcard` all resolve to canonical `Credit Card`."""
    ini = _write_ini(tmp_path, """\
Bank,Account Type,Account Number
Bank of America,credit-card,4111222233334444
""")
    rows = load_accounts(ini)
    assert rows[0]["account_type"] == "Credit Card"


def test_load_canonicalizes_case_insensitive(tmp_path):
    """Mixed-case input + space-separated multi-word labels both resolve."""
    ini = _write_ini(tmp_path, """\
Bank,Account Type,Account Number
BOFA,CREDIT CARD,4111222233334444
usaa,savings,9988776655
"Bank Of America",credit_card,5555444433332222
""")
    rows = load_accounts(ini)
    assert rows[0]["bank"] == "Bank of America"
    assert rows[0]["account_type"] == "Credit Card"
    assert rows[1]["bank"] == "USAA"
    assert rows[1]["account_type"] == "Savings"
    assert rows[2]["bank"] == "Bank of America"
    assert rows[2]["account_type"] == "Credit Card"


def test_load_unknown_bank_falls_back_to_literal(tmp_path):
    """Unknown bank names aren't dropped — they're kept verbatim, but
    bank_key_for will then return None for them (caller's job to handle)."""
    ini = _write_ini(tmp_path, """\
Bank,Account Type,Account Number
Imaginary Bank,Savings,1234567890
""")
    rows = load_accounts(ini)
    assert rows[0]["bank"] == "Imaginary Bank"


def test_account_number_match_after_stripping(tmp_path):
    """End-to-end: user types `4111 2222 3333 4444` in the ini; matching
    against digits-only filename suffixes still resolves."""
    ini = _write_ini(tmp_path, """\
Bank,Account Type,Account Number
Bank of America,Credit Card,4111 2222 3333 4444
""")
    rows = load_accounts(ini)
    assert find_matching_rows("4444", rows)[0]["account_number"] == "4111222233334444"
    assert find_matching_rows("33334444", rows)[0]["account_number"] == "4111222233334444"
    assert find_matching_rows("4111222233334444", rows)[0]["account_number"] == "4111222233334444"


def test_load_extra_columns_silently_ignored(tmp_path):
    """Old files with a 4th 'Last 4' column still parse; the column is
    just unused."""
    ini = _write_ini(tmp_path, """\
Bank,Account Type,Account Number,Last 4 of Account Number
USAA,Savings,99988875678,5678
""")
    rows = load_accounts(ini)
    assert len(rows) == 1
    assert rows[0]["account_number"] == "99988875678"


# --- delimiter / whitespace formats ------------------------------------------

def test_load_csv_with_spaces_around_commas(tmp_path):
    ini = _write_ini(tmp_path, """\
Bank , Account Type , Account Number
USAA ,  Savings ,  99988875678
USAA ,  Checking ,  55544439999
""")
    rows = load_accounts(ini)
    assert rows[0]["bank"] == "USAA"
    assert rows[0]["account_type"] == "Savings"
    assert rows[0]["account_number"] == "99988875678"


def test_load_tab_separated(tmp_path):
    ini = _write_ini(tmp_path, "Bank\tAccount Type\tAccount Number\n"
                              "USAA\tSavings\t99988875678\n"
                              "USAA\tChecking\t55544439999\n")
    rows = load_accounts(ini)
    assert len(rows) == 2
    assert rows[0]["account_number"] == "99988875678"


def test_load_whitespace_aligned(tmp_path):
    ini = _write_ini(tmp_path, """\
Bank             Account Type     Account Number
USAA             Savings          99988875678
USAA             Checking         55544439999
""")
    rows = load_accounts(ini)
    assert len(rows) == 2
    assert rows[0]["bank"] == "USAA"
    assert rows[0]["account_type"] == "Savings"


def test_load_whitespace_aligned_quoted_multiword(tmp_path):
    ini = _write_ini(tmp_path, """\
Bank             Account Type     Account Number
"Bank of America"  "Credit Card"  4111222233334444
USAA             Savings          99988875678
""")
    rows = load_accounts(ini)
    assert rows[0]["bank"] == "Bank of America"
    assert rows[0]["account_type"] == "Credit Card"
    assert rows[1]["bank"] == "USAA"


def test_load_quoted_values_in_csv(tmp_path):
    ini = _write_ini(tmp_path, """\
Bank,Account Type,Account Number
"Bank of America","Credit Card",4111222233334444
""")
    rows = load_accounts(ini)
    assert rows[0]["bank"] == "Bank of America"
    assert rows[0]["account_type"] == "Credit Card"


# --- dynamic suffix matching -------------------------------------------------

def test_find_matching_rows_full_equality():
    rows = [{"account_number": "12345678", "bank": "X", "account_type": "Y"}]
    assert find_matching_rows("12345678", rows) == rows


def test_find_matching_rows_4_digit_suffix():
    rows = [{"account_number": "12345678", "bank": "X", "account_type": "Y"}]
    assert find_matching_rows("5678", rows) == rows


def test_find_matching_rows_dynamic_length_suffix():
    """Any length 4+ that's a real suffix of an Account Number matches."""
    rows = [{"account_number": "123456789", "bank": "X", "account_type": "Y"}]
    assert find_matching_rows("6789", rows) == rows
    assert find_matching_rows("56789", rows) == rows
    assert find_matching_rows("456789", rows) == rows
    assert find_matching_rows("3456789", rows) == rows
    assert find_matching_rows("23456789", rows) == rows
    assert find_matching_rows("123456789", rows) == rows


def test_find_matching_rows_below_min_rejected():
    """Anything shorter than MIN_SUFFIX_LEN (4) is rejected unless it's the
    full Account Number."""
    rows = [{"account_number": "12345678", "bank": "X", "account_type": "Y"}]
    assert find_matching_rows("1", rows) == []
    assert find_matching_rows("12", rows) == []
    assert find_matching_rows("123", rows) == []
    assert find_matching_rows("678", rows) == []  # 3-char suffix — rejected


def test_find_matching_rows_short_full_match_still_works():
    """A 3-digit Account Number matches by full equality only."""
    rows = [{"account_number": "789", "bank": "X", "account_type": "Y"}]
    assert find_matching_rows("789", rows) == rows
    assert find_matching_rows("89", rows) == []  # below floor, not full


def test_find_matching_rows_non_digit_input_rejected():
    rows = [{"account_number": "12345678", "bank": "X", "account_type": "Y"}]
    assert find_matching_rows("abcd", rows) == []
    assert find_matching_rows("12a45678", rows) == []
    assert find_matching_rows("", rows) == []


def test_find_matching_rows_no_middle_or_left_match():
    """Suffix matching is right-aligned only — middle and left-aligned
    digit runs that happen to appear inside an Account Number must NOT
    match, even when they're 4+ characters long."""
    rows = [{"account_number": "1234567890", "bank": "X", "account_type": "Y"}]
    # Full Account Number (right-aligned) → match
    assert find_matching_rows("1234567890", rows) == rows
    # Right-aligned suffix → match
    assert find_matching_rows("7890", rows) == rows
    # Left-aligned prefix → no match
    assert find_matching_rows("1234", rows) == []
    # Middle-aligned → no match
    assert find_matching_rows("3456", rows) == []
    assert find_matching_rows("23456", rows) == []  # 5 chars but not a suffix


@pytest.mark.parametrize(
    "account_number,provided,expect_match",
    [
        # Below the 4-digit floor — only exact full-equality
        ("12345",     "1",      False),
        ("12345",     "12",     False),
        ("12345",     "123",    False),
        ("12345",     "1234",   False),  # 4 digits, but not a real suffix
        ("12345",     "2345",   True),   # 4-digit suffix
        ("12345",     "12345",  True),   # full

        # 6-digit account: 5-digit suffix now matches (was rejected
        # under the old "fixed shortcut" model)
        ("123456",    "3456",   True),
        ("123456",    "23456",  True),
        ("123456",    "123456", True),
        ("123456",    "23",     False),  # too short, not full

        # 9-digit account: any 4-9 digit right-aligned suffix matches
        ("123456789", "6789",      True),
        ("123456789", "56789",     True),
        ("123456789", "456789",    True),
        ("123456789", "3456789",   True),
        ("123456789", "23456789",  True),
        ("123456789", "123456789", True),
        # Left/middle never match
        ("123456789", "12345",     False),
        ("123456789", "23456",     False),

        # 16-digit Visa
        ("4111222233334444", "4444",             True),
        ("4111222233334444", "34444",            True),
        ("4111222233334444", "33334444",         True),
        ("4111222233334444", "4111222233334444", True),
        ("4111222233334444", "11122223333",      False),  # not at end
    ],
)
def test_match_dynamic_suffix_rules(account_number, provided, expect_match):
    rows = [{"account_number": account_number, "bank": "X", "account_type": "Y"}]
    matches = find_matching_rows(provided, rows)
    assert bool(matches) is expect_match


# --- Previous Account Number (reissued accounts) -----------------------------

def test_load_previous_account_number_column(tmp_path):
    """Optional 4th column parses; non-digits are stripped like the main
    Account Number; rows without a value get an empty string."""
    ini = _write_ini(tmp_path, """\
Bank,Account Type,Account Number,Previous Account Number
Bank of America,Credit Card,5000 6666 7777 8888,4111 2222 3333 4444
USAA,Savings,99988875678,
""")
    rows = load_accounts(ini)
    assert rows[0]["previous_account_number"] == "4111222233334444"
    assert rows[1]["previous_account_number"] == ""


def test_load_previous_column_absent_defaults_empty(tmp_path):
    """3-column files (the normal case) still load; the field is present
    and empty so downstream code never needs to special-case it."""
    ini = _write_ini(tmp_path, """\
Bank,Account Type,Account Number
USAA,Savings,99988875678
""")
    rows = load_accounts(ini)
    assert rows[0]["previous_account_number"] == ""


def test_load_previous_column_whitespace_aligned(tmp_path):
    ini = _write_ini(tmp_path, """\
Bank        Account Type        Account Number       Previous Account Number
BofA        Credit Card         5000 6666 7777 8888  4111 2222 3333 4444
USAA        Savings             9988776655
""")
    rows = load_accounts(ini)
    assert rows[0]["account_number"] == "5000666677778888"
    assert rows[0]["previous_account_number"] == "4111222233334444"
    assert rows[1]["previous_account_number"] == ""


def test_find_matching_rows_matches_previous_number_suffix():
    """Filename digits resolve through EITHER the current or the previous
    number — old archived files keep matching after a reissue."""
    rows = [{
        "account_number": "5000666677778888",
        "previous_account_number": "4111222233334444",
        "bank": "X", "account_type": "Y",
    }]
    assert find_matching_rows("8888", rows) == rows      # current suffix
    assert find_matching_rows("4444", rows) == rows      # previous suffix
    assert find_matching_rows("4111222233334444", rows) == rows  # previous full
    assert find_matching_rows("1234", rows) == []        # neither


def test_find_matching_rows_row_returned_once_when_both_match():
    rows = [{
        "account_number": "12347890",
        "previous_account_number": "56787890",
        "bank": "X", "account_type": "Y",
    }]
    assert find_matching_rows("7890", rows) == rows  # one entry, not two


def test_qfx_account_id_prefers_previous():
    row = {
        "account_number": "5000666677778888",
        "previous_account_number": "4111222233334444",
    }
    assert qfx_account_id(row) == "4111222233334444"


def test_qfx_account_id_falls_back_to_current():
    """Empty/absent previous number → current behavior (the Account
    Number itself is emitted)."""
    assert qfx_account_id({"account_number": "9988776655",
                           "previous_account_number": ""}) == "9988776655"
    assert qfx_account_id({"account_number": "9988776655"}) == "9988776655"


# --- bank registry lookup ----------------------------------------------------

def test_bank_key_for_resolves_registered_bank():
    row = {"bank": "USAA", "account_type": "Checking"}
    assert bank_key_for(row, BANKS) == "usaa-checking"


def test_bank_key_for_case_insensitive():
    row = {"bank": "usaa", "account_type": "CHECKING"}
    assert bank_key_for(row, BANKS) == "usaa-checking"


def test_bank_key_for_returns_none_for_unknown():
    row = {"bank": "Imaginary Bank", "account_type": "Savings"}
    assert bank_key_for(row, BANKS) is None


def test_filter_rows_for_bank():
    rows = [
        {"bank": "USAA", "account_type": "Savings", "account_number": "1"},
        {"bank": "USAA", "account_type": "Checking", "account_number": "2"},
        {"bank": "BofA", "account_type": "Credit Card", "account_number": "3"},
    ]
    out = filter_rows_for_bank(rows, "USAA", "Savings")
    assert len(out) == 1
    assert out[0]["account_number"] == "1"
