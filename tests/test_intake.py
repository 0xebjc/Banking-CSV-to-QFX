"""Tests for intake.py — planning the ingest of CSVs dropped into the
app's root folder.

Each test sets up a fresh tmp_path workspace (accounts.ini + dropped
CSVs in the root) and exercises plan_ingest() directly or the full
batch pipeline via convert.main([]). Real bank data is never touched.
"""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

import pytest

from accounts import load_accounts
from intake import (
    ARCHIVE_DIR,
    IngestError,
    _all_digit_runs,
    _extract_note,
    _match_filename_to_row,
    build_canonical_stem,
    plan_ingest,
)
from conftest import BOFA_CSV, USAA_CHECKING_CSV, USAA_SAVINGS_CSV


# ---------- helpers ---------------------------------------------------------

def _set_mtime(path: Path, year: int, month: int, day: int) -> None:
    """Force a file's mtime to a specific date so the YYYYMMDD prefix in
    the canonical name is deterministic."""
    ts = datetime(year, month, day, 12, 0, 0).timestamp()
    os.utime(path, (ts, ts))


# ---------- digit-run extraction --------------------------------------------

@pytest.mark.parametrize(
    "stem,expected",
    [
        ("April2026_1234", ["2026", "1234"]),       # both ≥ 4 digits, both kept
        ("April_2026_1234", ["2026", "1234"]),
        ("currentTransaction_1234", ["1234"]),
        ("bk_download_5566778899", ["5566778899"]), # 10-digit run
        ("January_2026_acct_1234567890", ["1234567890", "2026"]),  # sorted by length
        ("no_digits_here", []),
        ("123_short", []),                           # 3-digit run rejected (< 4)
        ("12_34_5678", ["5678"]),                    # only the 4+ run survives
    ],
)
def test_all_digit_runs(stem, expected):
    assert _all_digit_runs(stem) == expected


# ---------- note extraction --------------------------------------------------

@pytest.mark.parametrize(
    "stem,matched,expected_note",
    [
        # Trailing punctuation stripped, internal preserved
        ("April2026_1234",       "1234", "April2026"),
        ("April_2026_1234",      "1234", "April_2026"),
        ("currentTransaction_1234", "1234", "currentTransaction"),
        ("bk_download_5566778899", "5566778899", "bk_download"),
        # Leading punctuation stripped
        ("1234_April2026",       "1234", "April2026"),
        # Both edges stripped
        ("__1234_April2026__",   "1234", "April2026"),
        # Only the digit run, nothing else
        ("1234",                 "1234", ""),
        # Internal hyphens and dots survive
        ("Q1.export-2026_1234",  "1234", "Q1.export-2026"),
    ],
)
def test_extract_note(stem, matched, expected_note):
    assert _extract_note(stem, matched) == expected_note


# ---------- canonical name construction --------------------------------------

def test_build_canonical_stem_with_note():
    assert (
        build_canonical_stem("20260507", "bofa", "cc", "1234", "April2026")
        == "20260507_bofa_cc_1234_(April2026)"
    )


def test_build_canonical_stem_without_note():
    assert build_canonical_stem("20260507", "bofa", "cc", "1234", "") == "20260507_bofa_cc_1234"


def test_build_canonical_stem_collision_suffix_with_note():
    assert (
        build_canonical_stem("20260507", "bofa", "cc", "1234", "April2026", n=1)
        == "20260507_bofa_cc_1234_(April2026_1)"
    )
    assert (
        build_canonical_stem("20260507", "bofa", "cc", "1234", "April2026", n=5)
        == "20260507_bofa_cc_1234_(April2026_5)"
    )


def test_build_canonical_stem_collision_suffix_without_note():
    assert build_canonical_stem("20260507", "bofa", "cc", "1234", "", n=1) == "20260507_bofa_cc_1234_(1)"


# ---------- filename → row matching ------------------------------------------

def test_match_filename_unique():
    rows = [
        {"account_number": "4000111122221234", "bank": "Bank of America", "account_type": "Credit Card"},
    ]
    row, run, _ = _match_filename_to_row("April2026_1234", rows)
    assert row == rows[0]
    assert run == "1234"


def test_match_filename_picks_longer_run_first():
    """When several runs match the same row, the longest is returned."""
    rows = [
        {"account_number": "4000111122221234", "bank": "Bank of America", "account_type": "Credit Card"},
    ]
    # "1234" matches via 4-digit suffix; "11122221234" also matches as a longer suffix
    row, run, _ = _match_filename_to_row("foo_11122221234_bar", rows)
    assert row == rows[0]
    assert run == "11122221234"


def test_match_filename_no_match():
    rows = [
        {"account_number": "4000111122221234", "bank": "Bank of America", "account_type": "Credit Card"},
    ]
    row, run, runs = _match_filename_to_row("April2026_9999", rows)
    assert row is None and run is None
    assert "9999" in runs


def test_match_filename_no_digits():
    rows = [
        {"account_number": "4000111122221234", "bank": "Bank of America", "account_type": "Credit Card"},
    ]
    row, run, runs = _match_filename_to_row("bk_download", rows)
    assert row is None and run is None
    assert runs == []


def test_match_filename_ambiguous_across_banks():
    """Two different banks each match a different digit run in the
    filename → ambiguous, refuse to choose."""
    rows = [
        {"account_number": "1111111111111234", "bank": "Bank of America", "account_type": "Credit Card"},
        {"account_number": "9988775678",       "bank": "USAA",            "account_type": "Savings"},
    ]
    row, run, _ = _match_filename_to_row("export_1234_then_5678", rows)
    assert row is None and run is None


# ---------- plan_ingest fixtures ---------------------------------------------

@pytest.fixture
def drop_workspace(tmp_path, monkeypatch):
    """Bare app folder: accounts.ini only — tests drop their own files
    into the root."""
    from conftest import ACCOUNTS_INI
    (tmp_path / "accounts.ini").write_text(ACCOUNTS_INI)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _rows(ws):
    return load_accounts(ws / "accounts.ini")


# ---------- plan_ingest ------------------------------------------------------

def test_plan_computes_canonical_archive_dest(drop_workspace):
    src = drop_workspace / "April2026_1234.csv"
    src.write_text(BOFA_CSV)
    _set_mtime(src, 2026, 5, 7)

    plan = plan_ingest(src, _rows(drop_workspace))

    assert plan.dest == ARCHIVE_DIR / "20260507_bofa_cc_1234_(April2026).csv"
    assert plan.account_number == "4000111122221234"
    # Planning moves nothing.
    assert src.is_file()
    assert not plan.dest.exists()


def test_plan_uses_file_mtime_for_date_prefix(drop_workspace):
    src = drop_workspace / "exp_1234.csv"
    src.write_text(BOFA_CSV)
    _set_mtime(src, 2024, 3, 19)

    plan = plan_ingest(src, _rows(drop_workspace))
    assert plan.dest.name == "20240319_bofa_cc_1234_(exp).csv"


def test_plan_collision_appends_numeric_suffix(drop_workspace):
    """A source that resolves to an already-archived canonical name gets
    a `_N` suffix inside the parens."""
    target = drop_workspace / ARCHIVE_DIR / "20260507_bofa_cc_1234_(April2026).csv"
    target.parent.mkdir()
    target.write_text("# pre-existing")

    src = drop_workspace / "April2026_1234.csv"
    src.write_text(BOFA_CSV)
    _set_mtime(src, 2026, 5, 7)

    plan = plan_ingest(src, _rows(drop_workspace))
    assert plan.dest.name == "20260507_bofa_cc_1234_(April2026_1).csv"


def test_plan_empty_note_collision_uses_bare_number(drop_workspace):
    """Filename that's just digits → no note. Collision adds `(1)` etc."""
    target = drop_workspace / ARCHIVE_DIR / "20260507_bofa_cc_1234.csv"
    target.parent.mkdir()
    target.write_text("# pre-existing")

    src = drop_workspace / "1234.csv"
    src.write_text(BOFA_CSV)
    _set_mtime(src, 2026, 5, 7)

    plan = plan_ingest(src, _rows(drop_workspace))
    assert plan.dest.name == "20260507_bofa_cc_1234_(1).csv"


def test_plan_unmatched_file_raises(drop_workspace):
    """`8888888888` is not a suffix of any fixture account."""
    src = drop_workspace / "random_8888888888.csv"
    src.write_text(BOFA_CSV)
    with pytest.raises(IngestError, match="did not uniquely match"):
        plan_ingest(src, _rows(drop_workspace))


def test_plan_no_digits_ambiguous_content_raises(drop_workspace):
    """No digits AND the body matches two accounts sharing a schema
    (USAA savings + checking) → refuse to guess, ask for digits."""
    src = drop_workspace / "no_digits_here.csv"
    src.write_text(USAA_SAVINGS_CSV)
    with pytest.raises(IngestError, match="no digit sequence"):
        plan_ingest(src, _rows(drop_workspace))


def test_plan_no_digits_unique_content_fallback(drop_workspace):
    """A digit-less filename (banks sometimes export plain
    `transactions.csv`) still routes when the body validates against
    exactly ONE account's bank format."""
    src = drop_workspace / "transactions.csv"
    src.write_text(BOFA_CSV)  # only the BofA cc account's schema matches
    _set_mtime(src, 2026, 5, 7)

    plan = plan_ingest(src, _rows(drop_workspace))
    assert plan.dest.name == "20260507_bofa_cc_1234_(transactions).csv"
    assert plan.account_number == "4000111122221234"


def test_plan_no_digits_unmatched_content_raises(drop_workspace):
    """No digits and a body that matches no account's schema at all."""
    src = drop_workspace / "shopping_list.csv"
    src.write_text("milk,eggs,bread\n1,2,3\n")
    with pytest.raises(IngestError, match="no digit sequence"):
        plan_ingest(src, _rows(drop_workspace))


def test_plan_rejects_file_with_wrong_format_for_matched_bank(drop_workspace):
    """Filename digits route the file to BofA Credit Card, but the body
    is a USAA-style CSV — header validation refuses it."""
    src = drop_workspace / "Apr2026_1234.csv"
    src.write_text(USAA_SAVINGS_CSV)  # BofA digits, USAA body — mismatch
    with pytest.raises(IngestError, match="format validation failed"):
        plan_ingest(src, _rows(drop_workspace))


def test_plan_rejects_corrupt_csv(drop_workspace):
    """A file whose digits would otherwise match an account but whose
    contents aren't a recognisable CSV at all is also rejected."""
    src = drop_workspace / "garbage_1234.csv"
    src.write_text("\x00\x01binary\x02garbage\x03not even close to a CSV")
    with pytest.raises(IngestError, match="format validation failed"):
        plan_ingest(src, _rows(drop_workspace))


def test_plan_recognizes_already_canonical_filename(drop_workspace):
    """A file dropped with an ALREADY-canonical name (e.g. user moved a
    file back out of the archive) is planned AS-IS — the rename logic
    must not stack a new `(note)` wrapper around the existing one."""
    src = drop_workspace / "20260507_bofa_cc_1234_(April2026).csv"
    src.write_text(BOFA_CSV)

    plan = plan_ingest(src, _rows(drop_workspace))
    assert plan.dest.name == "20260507_bofa_cc_1234_(April2026).csv"


def test_plan_canonical_form_validates_format(drop_workspace):
    """Even canonical-named files have their content validated."""
    src = drop_workspace / "20260507_bofa_cc_1234_(forged).csv"
    src.write_text(USAA_SAVINGS_CSV)  # canonical BofA name, USAA body
    with pytest.raises(IngestError, match="format validation failed"):
        plan_ingest(src, _rows(drop_workspace))


# ---------- batch integration ------------------------------------------------

def test_batch_converts_then_archives_messy_drop(drop_workspace):
    """Full pipeline: drop a bank-named file in the root, run batch —
    QFX appears in the root, source lands in the archive canonically."""
    import convert

    src = drop_workspace / "April2026_1234.csv"
    src.write_text(BOFA_CSV)
    _set_mtime(src, 2026, 5, 7)

    rc = convert.main([])
    assert rc == 0
    assert not src.exists()
    assert (drop_workspace / ARCHIVE_DIR / "20260507_bofa_cc_1234_(April2026).csv").is_file()
    assert (drop_workspace / "20260507_bofa_cc_1234_(April2026).qfx").is_file()


def test_batch_routes_usaa_savings_vs_checking_separately(drop_workspace):
    """Two USAA files with different full Account Numbers each route to
    their canonical bank+type — savings vs checking."""
    import convert

    src_sa = drop_workspace / "bk_download_99988875678.csv"
    src_sa.write_text(USAA_SAVINGS_CSV)
    _set_mtime(src_sa, 2026, 5, 7)

    src_ca = drop_workspace / "bk_download_55544439999.csv"
    src_ca.write_text(USAA_CHECKING_CSV)
    _set_mtime(src_ca, 2026, 5, 7)

    rc = convert.main([])
    assert rc == 0
    assert (drop_workspace / ARCHIVE_DIR / "20260507_usaa_sa_99988875678_(bk_download).csv").is_file()
    assert (drop_workspace / ARCHIVE_DIR / "20260507_usaa_ca_55544439999_(bk_download).csv").is_file()


def test_batch_validates_each_file_independently(drop_workspace):
    """One good file, one bad file → good one converts + archives, bad
    one stays in the root."""
    import convert

    good = drop_workspace / "Apr2026_1234.csv"
    good.write_text(BOFA_CSV)
    _set_mtime(good, 2026, 5, 7)

    bad = drop_workspace / "Apr2026_5678.csv"   # USAA-savings digits…
    bad.write_text(BOFA_CSV)                    # …but BofA body

    rc = convert.main([])
    assert rc == 1
    assert (drop_workspace / ARCHIVE_DIR / "20260507_bofa_cc_1234_(Apr2026).csv").is_file()
    assert not good.exists()
    assert bad.is_file()  # bad file stays in the root


def test_batch_logs_unmatched_files(drop_workspace):
    """Unmatched drops show up in the run-error log and stay put.
    (USAA body with no digits is ambiguous — savings and checking share
    a schema — so neither digit matching nor content matching helps.)"""
    import convert

    bad = drop_workspace / "no_digits_here.csv"
    bad.write_text(USAA_SAVINGS_CSV)

    rc = convert.main([])
    assert rc == 1
    assert bad.is_file()  # not moved

    logs = list((drop_workspace / "logs").glob("*_run_errors.log"))
    assert len(logs) == 1
    assert "no_digits_here.csv" in logs[0].read_text()


def test_batch_converts_digitless_file_via_content(drop_workspace):
    """End-to-end: `transactions.csv` (no digits) with a BofA body
    converts and archives under the account's last-4."""
    import convert

    src = drop_workspace / "transactions.csv"
    src.write_text(BOFA_CSV)
    _set_mtime(src, 2026, 5, 7)

    rc = convert.main([])
    assert rc == 0
    assert not src.exists()
    assert (drop_workspace / ARCHIVE_DIR / "20260507_bofa_cc_1234_(transactions).csv").is_file()
    assert (drop_workspace / "20260507_bofa_cc_1234_(transactions).qfx").is_file()


def test_batch_skips_non_csv_files(drop_workspace):
    """Files that aren't .csv (case-insensitive) are ignored — the app's
    own accounts.ini, .exe, etc. live in the same folder."""
    import convert

    txt = drop_workspace / "notes.txt"
    txt.write_text("not a csv")
    rc = convert.main([])
    assert rc == 0
    assert txt.is_file()


def test_batch_uppercase_csv_extension(drop_workspace):
    """`.CSV` extension also gets ingested (archived as lowercase .csv)."""
    import convert

    src = drop_workspace / "exp_1234.CSV"
    src.write_text(BOFA_CSV)
    _set_mtime(src, 2026, 5, 7)

    rc = convert.main([])
    assert rc == 0
    assert (drop_workspace / ARCHIVE_DIR / "20260507_bofa_cc_1234_(exp).csv").is_file()


def test_f_mode_validates_format(drop_workspace, tmp_path):
    """`-f` bypasses ingest, so the validator runs there as a safety net."""
    import convert

    sub = tmp_path / "sub"
    sub.mkdir()
    bad = sub / "20260507_bofa_cc_1234.csv"
    bad.write_text(USAA_SAVINGS_CSV)  # filename says BofA Credit Card, body is USAA

    with pytest.raises(SystemExit) as e:
        convert.main(["-f", str(bad)])
    assert "format validation failed" in str(e.value)
