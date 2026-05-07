"""Tests for ofx.py: header format, account-type-specific wrappers,
transaction tags, FITID determinism, and ASCII scrubbing."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

import pytest

from ofx import AccountInfo, Transaction, stable_fitid, write_qfx


def _txn(date="2026-01-05", amount="-12.34", fitid="ABC123", name="Test", memo="", trntype=""):
    return Transaction(
        date_posted=datetime.fromisoformat(date),
        amount=Decimal(amount),
        fitid=fitid,
        name=name,
        memo=memo,
        trntype=trntype,
    )


def test_header_is_ofx_102_sgml():
    qfx = write_qfx(
        AccountInfo(acct_type="BANK", acct_id="1234", bank_id="111000025"),
        [_txn()],
    )
    assert qfx.startswith("OFXHEADER:100\r\n")
    assert "DATA:OFXSGML\r\n" in qfx
    assert "VERSION:102\r\n" in qfx
    assert "ENCODING:USASCII\r\n" in qfx
    # Header / body separated by a blank line
    assert "\r\n\r\n<OFX>" in qfx


def test_credit_card_uses_ccacctfrom_wrapper():
    qfx = write_qfx(
        AccountInfo(acct_type="CREDITCARD", acct_id="9999", org="B1", fid="6812", intu_bid="6812"),
        [_txn()],
    )
    assert "<CREDITCARDMSGSRSV1>" in qfx
    assert "<CCSTMTTRNRS>" in qfx
    assert "<CCACCTFROM>" in qfx
    assert "<ACCTID>9999" in qfx
    assert "<INTU.BID>6812" in qfx
    assert "<BANKACCTFROM>" not in qfx
    assert "<ACCTTYPE>" not in qfx


def test_bank_account_uses_bankacctfrom_with_accttype():
    qfx = write_qfx(
        AccountInfo(
            acct_type="BANK", acct_id="55544439999", bank_id="314074269",
            bank_acct_type="CHECKING", org="USAA", fid="24591",
        ),
        [_txn()],
    )
    assert "<BANKMSGSRSV1>" in qfx
    assert "<STMTTRNRS>" in qfx
    assert "<BANKACCTFROM>" in qfx
    assert "<BANKID>314074269" in qfx
    assert "<ACCTID>55544439999" in qfx
    assert "<ACCTTYPE>CHECKING" in qfx


def test_each_transaction_has_required_leaf_tags():
    qfx = write_qfx(
        AccountInfo(acct_type="CREDITCARD", acct_id="1"),
        [_txn(fitid="UNIQ001", name="Coffee Shop", memo="Town", trntype="DEBIT")],
    )
    assert "<STMTTRN>" in qfx
    assert "<TRNTYPE>DEBIT" in qfx
    assert "<DTPOSTED>20260105120000" in qfx
    assert "<TRNAMT>-12.34" in qfx
    assert "<FITID>UNIQ001" in qfx
    assert "<NAME>Coffee Shop" in qfx
    assert "<MEMO>Town" in qfx
    assert qfx.count("</STMTTRN>") == 1


def test_trntype_inferred_from_amount_sign():
    qfx = write_qfx(
        AccountInfo(acct_type="BANK", acct_id="1", bank_id="111000025"),
        [
            _txn(amount="-1.00", fitid="A", trntype=""),  # → DEBIT
            _txn(amount="50.00", fitid="B", trntype=""),  # → CREDIT
        ],
    )
    assert "<TRNTYPE>DEBIT" in qfx
    assert "<TRNTYPE>CREDIT" in qfx


def test_name_field_is_truncated_to_32_chars():
    long_name = "X" * 100
    qfx = write_qfx(
        AccountInfo(acct_type="CREDITCARD", acct_id="1"),
        [_txn(name=long_name, fitid="LN")],
    )
    # The NAME line should contain exactly 32 X's, not 100
    line = next(ln for ln in qfx.splitlines() if ln.startswith("<NAME>"))
    assert line == "<NAME>" + ("X" * 32)


def test_unicode_chars_stripped_to_ascii():
    qfx = write_qfx(
        AccountInfo(acct_type="CREDITCARD", acct_id="1"),
        [_txn(name="Café Über", memo="Naïve São Paulo", fitid="U1")],
    )
    # Latin diacritics get NFKD-stripped; the file remains ASCII-safe.
    qfx.encode("ascii")  # would raise if any non-ASCII slipped through


def test_sgml_reserved_chars_escaped():
    qfx = write_qfx(
        AccountInfo(acct_type="CREDITCARD", acct_id="1"),
        [_txn(name="A & B <test>", fitid="X")],
    )
    assert "&amp;" in qfx
    assert "&lt;" in qfx
    assert "&gt;" in qfx
    assert "<NAME>A & B <test>" not in qfx


def test_empty_transaction_list_raises():
    with pytest.raises(ValueError):
        write_qfx(AccountInfo(acct_type="CREDITCARD", acct_id="1"), [])


def test_stable_fitid_deterministic():
    a = stable_fitid("2026-02-04", "1.23", "INTEREST PAID")
    b = stable_fitid("2026-02-04", "1.23", "INTEREST PAID")
    assert a == b
    assert len(a) == 20


def test_stable_fitid_distinct_inputs_distinct_outputs():
    a = stable_fitid("2026-02-04", "1.23", "INTEREST PAID")
    b = stable_fitid("2026-02-04", "1.23", "INTEREST PAID", "#2")
    assert a != b


def test_dtstart_dtend_span_matches_transactions():
    qfx = write_qfx(
        AccountInfo(acct_type="CREDITCARD", acct_id="1"),
        [
            _txn(date="2026-01-01", fitid="A"),
            _txn(date="2026-03-15", fitid="B"),
            _txn(date="2026-02-10", fitid="C"),
        ],
    )
    assert "<DTSTART>20260101120000" in qfx
    assert "<DTEND>20260315120000" in qfx
