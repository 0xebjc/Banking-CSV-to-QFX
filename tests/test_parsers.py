"""Tests for parsers/bofa_credit.py and parsers/usaa.py.

Drives each parser against a synthetic CSV in tmp_path and asserts the
parsed Transaction list matches expected behavior (skips, FITID strategy,
TRNTYPE inference, same-day disambiguation)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from parsers import bofa_credit, usaa, usbank
from conftest import (
    BOFA_CSV,
    USAA_CHECKING_CSV,
    USAA_SAVINGS_CSV,
    USAA_SAVINGS_SAMEDAY_CSV,
    USBANK_CSV,
)


def _write(tmp_path, name, body):
    p = tmp_path / name
    p.write_text(body)
    return p


# ----- BofA ------------------------------------------------------------------

def test_bofa_skips_tempret_pending_row(tmp_path):
    csv = _write(tmp_path, "bofa.csv", BOFA_CSV)
    txns = bofa_credit.parse(csv)
    # 4 rows in fixture, 1 TEMPRET pending — 3 expected
    assert len(txns) == 3


def test_bofa_uses_reference_number_as_fitid(tmp_path):
    csv = _write(tmp_path, "bofa.csv", BOFA_CSV)
    txns = bofa_credit.parse(csv)
    fitids = {t.fitid for t in txns}
    assert "REF000000000000000001" in fitids
    assert "REF000000000000000002" in fitids
    assert "REF000000000000000003" in fitids


def test_bofa_amount_signs_preserved(tmp_path):
    csv = _write(tmp_path, "bofa.csv", BOFA_CSV)
    txns = {t.fitid: t for t in bofa_credit.parse(csv)}
    assert txns["REF000000000000000001"].amount == Decimal("-12.34")
    assert txns["REF000000000000000003"].amount == Decimal("1000.00")


def test_bofa_dates_parsed_from_us_format(tmp_path):
    csv = _write(tmp_path, "bofa.csv", BOFA_CSV)
    dates = {t.date_posted for t in bofa_credit.parse(csv)}
    assert datetime(2026, 1, 5) in dates
    assert datetime(2026, 1, 4) in dates
    assert datetime(2026, 1, 3) in dates


# ----- USAA ------------------------------------------------------------------

def test_usaa_skips_pending_status(tmp_path):
    csv = _write(tmp_path, "u.csv", USAA_SAVINGS_CSV)
    txns = usaa.parse(csv)
    # 3 rows: 2 Posted + 1 Pending — 2 expected
    assert len(txns) == 2


def test_usaa_interest_mapped_to_int_trntype(tmp_path):
    csv = _write(tmp_path, "u.csv", USAA_SAVINGS_CSV)
    txns = usaa.parse(csv)
    interest = next(t for t in txns if "Interest" in t.name)
    assert interest.trntype == "INT"


def test_usaa_transfer_mapped_to_xfer_trntype(tmp_path):
    csv = _write(tmp_path, "u.csv", USAA_SAVINGS_CSV)
    txns = usaa.parse(csv)
    xfer = next(t for t in txns if "Transfer" in t.name)
    assert xfer.trntype == "XFER"


def test_usaa_check_mapped_to_check_trntype(tmp_path):
    csv = _write(tmp_path, "u.csv", USAA_CHECKING_CSV)
    txns = usaa.parse(csv)
    chk = next(t for t in txns if "Test Check" in t.name)
    assert chk.trntype == "CHECK"


def test_usaa_extracts_check_num_with_leading_zeros_stripped(tmp_path):
    """USAA writes check numbers as 'CHECK # 0000001234'; extract the
    significant digits (1234) into the CHECKNUM field so the QFX
    has <CHECKNUM> for YNAB."""
    csv = _write(tmp_path, "u.csv", USAA_CHECKING_CSV)
    txns = usaa.parse(csv)
    chk = next(t for t in txns if "Test Check" in t.name)
    assert chk.check_num == "1234"


def test_usaa_check_num_only_set_for_check_rows(tmp_path):
    """Non-check rows have empty check_num."""
    csv = _write(tmp_path, "u.csv", USAA_CHECKING_CSV)
    txns = usaa.parse(csv)
    non_checks = [t for t in txns if t.trntype != "CHECK"]
    assert all(t.check_num == "" for t in non_checks)


def test_usaa_qfx_emits_checknum_for_check_rows(tmp_path):
    """End-to-end: parsed USAA → write_qfx round-trip emits <CHECKNUM>
    for each CHECK row and only for those rows."""
    from ofx import AccountInfo, write_qfx
    csv = _write(tmp_path, "u.csv", USAA_CHECKING_CSV)
    txns = usaa.parse(csv)
    qfx = write_qfx(
        AccountInfo(acct_type="BANK", acct_id="9999", bank_id="314074269",
                    bank_acct_type="CHECKING", org="USAA"),
        txns,
    )
    assert "<CHECKNUM>1234" in qfx
    n_checks = sum(1 for t in txns if t.trntype == "CHECK")
    assert qfx.count("<CHECKNUM>") == n_checks


def test_usaa_payroll_mapped_to_directdep(tmp_path):
    csv = _write(tmp_path, "u.csv", USAA_CHECKING_CSV)
    txns = usaa.parse(csv)
    pay = next(t for t in txns if "Payroll" in t.name)
    assert pay.trntype == "DIRECTDEP"


def test_usaa_fitid_deterministic_across_runs(tmp_path):
    csv = _write(tmp_path, "u.csv", USAA_SAVINGS_CSV)
    a = [t.fitid for t in usaa.parse(csv)]
    b = [t.fitid for t in usaa.parse(csv)]
    assert a == b
    assert all(len(f) == 20 for f in a)


def test_usaa_same_day_duplicates_get_distinct_fitids(tmp_path):
    csv = _write(tmp_path, "u.csv", USAA_SAVINGS_SAMEDAY_CSV)
    txns = usaa.parse(csv)
    assert len(txns) == 2
    assert txns[0].fitid != txns[1].fitid


def test_usaa_default_amount_signs(tmp_path):
    csv = _write(tmp_path, "u.csv", USAA_CHECKING_CSV)
    txns = {t.name: t for t in usaa.parse(csv)}
    assert txns["Test Grocery"].amount == Decimal("-45.67")
    assert txns["Test Payroll"].amount == Decimal("2000.00")


# ----- header-schema validators ----------------------------------------------

def test_bofa_validate_accepts_well_formed_header(tmp_path):
    csv = _write(tmp_path, "f.csv", BOFA_CSV)
    assert bofa_credit.validate(csv) is None


def test_bofa_validate_rejects_wrong_header(tmp_path):
    bad = _write(tmp_path, "f.csv",
                 "Date,Reference,Vendor,Amount\n"
                 "01/01/2026,A,B,1.00\n")
    msg = bofa_credit.validate(bad)
    assert msg is not None
    assert "unexpected" in msg.lower()


def test_bofa_validate_rejects_empty_file(tmp_path):
    empty = tmp_path / "empty.csv"
    empty.write_text("")
    msg = bofa_credit.validate(empty)
    assert msg is not None
    assert "empty" in msg.lower()


def test_bofa_validate_accepts_case_variant_header(tmp_path):
    """Header comparison is case-insensitive — banks occasionally
    capitalize differently across exports."""
    csv = _write(tmp_path, "f.csv",
                 "POSTED DATE,REFERENCE NUMBER,PAYEE,ADDRESS,AMOUNT\n"
                 "01/01/2026,REF1,Test,Town,-1.00\n")
    assert bofa_credit.validate(csv) is None


def test_usaa_validate_accepts_well_formed_header(tmp_path):
    csv = _write(tmp_path, "u.csv", USAA_SAVINGS_CSV)
    assert usaa.validate(csv) is None


def test_usaa_validate_rejects_wrong_header(tmp_path):
    bad = _write(tmp_path, "u.csv",
                 "When,What,How Much,Status\n"
                 "2026-01-01,X,1.00,Posted\n")
    msg = usaa.validate(bad)
    assert msg is not None


def test_validate_rejects_bofa_csv_for_usaa_parser(tmp_path):
    """A BofA-shaped file accidentally routed to the USAA parser
    (e.g., digits suffix-match collision) is rejected by USAA's
    validator before any parsing happens."""
    csv = _write(tmp_path, "f.csv", BOFA_CSV)
    msg = usaa.validate(csv)
    assert msg is not None
    assert "unexpected" in msg.lower()


# ----- US Bank ---------------------------------------------------------------

def test_usbank_validate_accepts_well_formed(tmp_path):
    csv = _write(tmp_path, "u.csv", USBANK_CSV)
    assert usbank.validate(csv) is None


def test_usbank_validate_rejects_wrong_header(tmp_path):
    bad = _write(tmp_path, "u.csv",
                 "Date,Description,Amount\n2026-01-01,X,1.00\n")
    msg = usbank.validate(bad)
    assert msg is not None and "unexpected" in msg.lower()


def test_usbank_parse_basic_credit_debit(tmp_path):
    csv = _write(tmp_path, "u.csv", USBANK_CSV)
    txns = usbank.parse(csv)
    by_name = {t.name: t for t in txns}
    assert by_name["TEST DEPOSIT NAME"].trntype == "CREDIT"
    assert by_name["TEST DEPOSIT NAME"].amount == Decimal("100.00")
    assert by_name["TEST DEBIT"].trntype == "DEBIT"
    assert by_name["TEST DEBIT"].amount == Decimal("-50.00")


def test_usbank_parse_handles_check_with_checknum(tmp_path):
    csv = _write(tmp_path, "u.csv", USBANK_CSV)
    txns = usbank.parse(csv)
    chk = next(t for t in txns if t.trntype == "CHECK")
    assert chk.check_num == "9876"
    # NAME is preserved verbatim from the CSV; check number lives only
    # in the <CHECKNUM> tag — matches how the bank writes its own QFX.
    assert chk.name == "CHECK"
    assert chk.amount == Decimal("-200.00")


def test_usbank_parse_strips_boilerplate_memo(tmp_path):
    """The 'Download from usbank.com.' memo is uninformative — drop it."""
    csv = _write(tmp_path, "u.csv", USBANK_CSV)
    txns = usbank.parse(csv)
    assert all(t.memo == "" for t in txns)


def test_usbank_parse_keeps_meaningful_memo(tmp_path):
    csv = _write(tmp_path, "u.csv",
                 '"Date","Transaction","Name","Memo","Amount"\n'
                 '"2026-04-30","CREDIT","TEST","Real memo from bank","1.00"\n')
    txns = usbank.parse(csv)
    assert txns[0].memo == "Real memo from bank"


def test_usbank_fitid_deterministic(tmp_path):
    csv = _write(tmp_path, "u.csv", USBANK_CSV)
    a = [t.fitid for t in usbank.parse(csv)]
    b = [t.fitid for t in usbank.parse(csv)]
    assert a == b
    assert all(len(f) == 20 for f in a)


def test_usbank_parse_emits_check_num_in_qfx(tmp_path):
    """End-to-end: parser → write_qfx round-trip emits <CHECKNUM>."""
    from ofx import AccountInfo, write_qfx
    csv = _write(tmp_path, "u.csv", USBANK_CSV)
    txns = usbank.parse(csv)
    qfx = write_qfx(
        AccountInfo(acct_type="BANK", acct_id="9999", bank_id="091000022",
                    bank_acct_type="CHECKING", org="U.S. Bank"),
        txns,
    )
    assert "<CHECKNUM>9876" in qfx
    # And NOT for the non-check rows
    assert qfx.count("<CHECKNUM>") == 1


# ----- unreadable rows fail the file; pending rows are listed ---------------

import pytest
from ofx import ParseError, AccountInfo, Transaction, write_qfx

_BOFA_H = "Posted Date,Reference Number,Payee,Address,Amount\n"


@pytest.mark.parametrize("row", [
    '01/05/2026,R1,P,A,"-1,234.56"',
    "01/05/2026,R1,P,A,$5.00",
    "01/05/2026,R1,P,A,(3.00)",
    "2026-01-05,R1,P,A,-3.00",
])
def test_bofa_unreadable_row_raises(tmp_path, row):
    csv = _write(tmp_path, "b.csv", _BOFA_H + "01/04/2026,R0,OK,A,-1.00\n" + row + "\n")
    with pytest.raises(ParseError, match="line 3"):
        bofa_credit.parse(csv)


def test_usaa_unreadable_row_raises(tmp_path):
    csv = _write(tmp_path, "u.csv", USAA_SAVINGS_CSV + '02/01/2026,"X","X",Other,1.00,Posted\n')
    with pytest.raises(ParseError, match="line 5"):
        usaa.parse(csv)


def test_usbank_unreadable_row_raises(tmp_path):
    csv = _write(tmp_path, "s.csv", USBANK_CSV + '"2026-05-06","DEBIT","X","","1,000.00"\n')
    with pytest.raises(ParseError, match="line 6"):
        usbank.parse(csv)


def test_pending_rows_are_listed(tmp_path, capsys):
    bofa_credit.parse(_write(tmp_path, "b.csv", BOFA_CSV))
    usaa.parse(_write(tmp_path, "u.csv", USAA_SAVINGS_CSV))
    out = capsys.readouterr().out
    assert "[bofa-credit] Skipped 1 pending rows" in out
    assert "pending: PENDING RETURN ITEM  100.00" in out
    assert "[usaa] Skipped 1 pending rows" in out


def test_bofa_posted_rows_without_reference_get_distinct_stable_fitids(tmp_path):
    body = _BOFA_H + "01/05/2026,,COFFEE,A,-4.00\n01/05/2026,TEMPRET,COFFEE,A,-4.00\n"
    first = [t.fitid for t in bofa_credit.parse(_write(tmp_path, "b.csv", body))]
    again = [t.fitid for t in bofa_credit.parse(tmp_path / "b.csv")]
    assert len(set(first)) == 2
    assert first == again


def _name_line(name):
    q = write_qfx(
        AccountInfo("CREDITCARD", "1"),
        [Transaction(datetime(2026, 1, 1), Decimal("-1"), "F", name)],
    )
    return next(l for l in q.splitlines() if l.startswith("<NAME>"))[len("<NAME>"):]


def test_name_truncated_to_32_chars_without_splitting_entity():
    # entity would straddle the limit → dropped whole, never "&am"
    assert _name_line("A" * 29 + "&B Store") == "A" * 29
    assert _name_line("A" * 20 + "&B Store and more") == "A" * 20 + "&amp;B Store"
    assert _name_line("B" * 40) == "B" * 32
    assert _name_line("AT&T") == "AT&amp;T"
