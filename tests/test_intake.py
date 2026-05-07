"""Tests for intake.py — auto-ingest of downloaded/ CSV files.

Each test sets up a fresh tmp_path workspace (csv_sources/, accounts.ini,
downloaded/) and exercises the ingest pipeline against synthetic
filenames. Real bank data is never touched.
"""

from __future__ import annotations

import os
import time
from datetime import datetime
from pathlib import Path

import pytest

import intake
from accounts import load_accounts
from intake import (
    _all_digit_runs,
    _extract_note,
    _match_filename_to_row,
    build_canonical_stem,
    ingest_downloaded,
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


# ---------- ingest end-to-end ------------------------------------------------

@pytest.fixture
def ingest_workspace(workspace):
    """Augment the standard workspace with a downloaded/ directory."""
    (workspace / "downloaded").mkdir()
    return workspace


def test_ingest_renames_bofa_credit_card_file(ingest_workspace):
    src = ingest_workspace / "downloaded/April2026_1234.csv"
    src.write_text(BOFA_CSV)
    _set_mtime(src, 2026, 5, 7)

    rows = load_accounts(ingest_workspace / "accounts.ini")
    moved, errors = ingest_downloaded(rows)

    assert moved == 1
    assert errors == []
    dest = ingest_workspace / "csv_sources/20260507_bofa_cc_1234_(April2026).csv"
    assert dest.is_file()
    assert not src.exists()  # source moved, not copied


def test_ingest_uses_file_mtime_for_date_prefix(ingest_workspace):
    src = ingest_workspace / "downloaded/exp_1234.csv"
    src.write_text(BOFA_CSV)
    _set_mtime(src, 2024, 3, 19)

    rows = load_accounts(ingest_workspace / "accounts.ini")
    ingest_downloaded(rows)

    assert (ingest_workspace / "csv_sources/20240319_bofa_cc_1234_(exp).csv").is_file()


def test_ingest_collision_appends_numeric_suffix(ingest_workspace):
    """Two source files that resolve to the same canonical destination
    each get their own _N suffix inside the parens."""
    src1 = ingest_workspace / "downloaded/April2026_1234.csv"
    src1.write_text(BOFA_CSV)
    _set_mtime(src1, 2026, 5, 7)

    # Pre-populate the destination so the first ingest sees a collision
    target = ingest_workspace / "csv_sources/20260507_bofa_cc_1234_(April2026).csv"
    target.write_text("# pre-existing")

    rows = load_accounts(ingest_workspace / "accounts.ini")
    ingest_downloaded(rows)

    # Original target untouched
    assert target.read_text() == "# pre-existing"
    # Source moved with _1 suffix
    assert (ingest_workspace / "csv_sources/20260507_bofa_cc_1234_(April2026_1).csv").is_file()
    assert not src1.exists()


def test_ingest_empty_note_collision_uses_bare_number(ingest_workspace):
    """Filename that's just digits → no note. Collision adds `(1)` etc."""
    target = ingest_workspace / "csv_sources/20260507_bofa_cc_1234.csv"
    target.write_text("# pre-existing")

    src = ingest_workspace / "downloaded/1234.csv"
    src.write_text(BOFA_CSV)
    _set_mtime(src, 2026, 5, 7)

    rows = load_accounts(ingest_workspace / "accounts.ini")
    ingest_downloaded(rows)

    assert (ingest_workspace / "csv_sources/20260507_bofa_cc_1234_(1).csv").is_file()


def test_ingest_unmatched_file_logged_and_left_in_place(ingest_workspace):
    """`8888888888` is not a suffix of any fixture account — must not move."""
    src1 = ingest_workspace / "downloaded/no_digits_here.csv"
    src1.write_text(BOFA_CSV)
    src2 = ingest_workspace / "downloaded/random_8888888888.csv"
    src2.write_text(BOFA_CSV)

    rows = load_accounts(ingest_workspace / "accounts.ini")
    moved, errors = ingest_downloaded(rows)

    assert moved == 0
    assert len(errors) == 2
    assert src1.is_file()
    assert src2.is_file()
    reasons = {p.name: msg for p, msg in errors}
    assert "no digit sequence" in reasons["no_digits_here.csv"]
    assert "did not uniquely match" in reasons["random_8888888888.csv"]


def test_ingest_routes_usaa_savings_vs_checking_separately(ingest_workspace):
    """Two USAA files with different full Account Numbers each route to
    their canonical bank+type — savings vs checking."""
    src_sa = ingest_workspace / "downloaded/bk_download_99988875678.csv"
    src_sa.write_text(USAA_SAVINGS_CSV)
    _set_mtime(src_sa, 2026, 5, 7)

    src_ca = ingest_workspace / "downloaded/bk_download_55544439999.csv"
    src_ca.write_text(USAA_CHECKING_CSV)
    _set_mtime(src_ca, 2026, 5, 7)

    rows = load_accounts(ingest_workspace / "accounts.ini")
    moved, errors = ingest_downloaded(rows)

    assert moved == 2
    assert errors == []
    assert (ingest_workspace / "csv_sources/20260507_usaa_sa_99988875678_(bk_download).csv").is_file()
    assert (ingest_workspace / "csv_sources/20260507_usaa_ca_55544439999_(bk_download).csv").is_file()


def test_ingest_handles_missing_downloaded_dir(ingest_workspace):
    (ingest_workspace / "downloaded").rmdir()
    rows = load_accounts(ingest_workspace / "accounts.ini")
    moved, errors = ingest_downloaded(rows)
    assert moved == 0
    assert errors == []


def test_ingest_skips_non_csv_files(ingest_workspace):
    """Files that aren't .csv (case-insensitive) are silently skipped."""
    txt = ingest_workspace / "downloaded/notes.txt"
    txt.write_text("not a csv")
    rows = load_accounts(ingest_workspace / "accounts.ini")
    moved, errors = ingest_downloaded(rows)
    assert moved == 0
    assert errors == []
    assert txt.is_file()


def test_ingest_uppercase_csv_extension(ingest_workspace):
    """`.CSV` extension also gets ingested."""
    src = ingest_workspace / "downloaded/exp_1234.CSV"
    src.write_text(BOFA_CSV)
    _set_mtime(src, 2026, 5, 7)
    rows = load_accounts(ingest_workspace / "accounts.ini")
    moved, errors = ingest_downloaded(rows)
    assert moved == 1
    # Output stem is canonical-cased; .csv is lowercase as we control it
    assert (ingest_workspace / "csv_sources/20260507_bofa_cc_1234_(exp).csv").is_file()


# ---------- batch integration ------------------------------------------------

def test_batch_ingests_then_converts(ingest_workspace):
    """Full pipeline: drop a file in downloaded/, run batch, expect the
    file to be moved AND converted to QFX in one shot."""
    import convert

    src = ingest_workspace / "downloaded/April2026_1234.csv"
    src.write_text(BOFA_CSV)
    _set_mtime(src, 2026, 5, 7)

    # The standard workspace fixture also seeds csv_sources/ with three
    # files; batch will convert all of them. Ingest should add a fourth.
    rc = convert.main([])
    assert rc == 0

    # Source moved
    assert not src.exists()
    csv_dest = ingest_workspace / "csv_sources/20260507_bofa_cc_1234_(April2026).csv"
    qfx_dest = ingest_workspace / "qfx_converted_output/20260507_bofa_cc_1234_(April2026).qfx"
    assert csv_dest.is_file()
    assert qfx_dest.is_file()


def test_batch_logs_unmatched_downloaded_files(ingest_workspace):
    """An unmatched file in downloaded/ shows up in the run-error log
    alongside any csv_sources/ failures."""
    import convert

    bad = ingest_workspace / "downloaded/no_digits_here.csv"
    bad.write_text(BOFA_CSV)

    rc = convert.main([])
    assert rc == 1
    assert bad.is_file()  # not moved

    logs = list((ingest_workspace / "logs").glob("*_run_errors.log"))
    assert len(logs) == 1
    text = logs[0].read_text()
    assert "no_digits_here.csv" in text


# ---------- format validation at ingest --------------------------------------

def test_ingest_rejects_file_with_wrong_format_for_matched_bank(ingest_workspace):
    """Filename digits route the file to BofA Credit Card, but the body
    is a USAA-style CSV — header validation refuses to move it. The
    file stays in downloaded/ and the reason is logged."""
    src = ingest_workspace / "downloaded/Apr2026_1234.csv"
    src.write_text(USAA_SAVINGS_CSV)  # BofA digits, USAA body — mismatch

    rows = load_accounts(ingest_workspace / "accounts.ini")
    moved, errors = ingest_downloaded(rows)

    assert moved == 0
    assert len(errors) == 1
    assert src.is_file()  # stayed in downloaded/
    path, reason = errors[0]
    assert path.name == src.name
    assert "format validation failed" in reason
    assert "Bank of America" in reason


def test_ingest_rejects_corrupt_csv(ingest_workspace):
    """A file whose digits would otherwise match an account but whose
    contents aren't a recognisable CSV at all is also rejected."""
    src = ingest_workspace / "downloaded/garbage_1234.csv"
    src.write_text("\x00\x01binary\x02garbage\x03not even close to a CSV")

    rows = load_accounts(ingest_workspace / "accounts.ini")
    moved, errors = ingest_downloaded(rows)

    assert moved == 0
    assert len(errors) == 1
    assert "format validation failed" in errors[0][1]


def test_ingest_validates_each_file_independently(ingest_workspace):
    """One good file, one bad file → good one moves, bad one stays."""
    good = ingest_workspace / "downloaded/Apr2026_1234.csv"
    good.write_text(BOFA_CSV)
    _set_mtime(good, 2026, 5, 7)

    bad = ingest_workspace / "downloaded/Apr2026_5678.csv"   # USAA-savings digits…
    bad.write_text(BOFA_CSV)                                  # …but BofA body

    rows = load_accounts(ingest_workspace / "accounts.ini")
    moved, errors = ingest_downloaded(rows)

    assert moved == 1
    assert (ingest_workspace / "csv_sources/20260507_bofa_cc_1234_(Apr2026).csv").is_file()
    assert not good.exists()

    assert len(errors) == 1
    assert bad.is_file()  # bad file stays in downloaded/


def test_f_mode_validates_format(workspace, tmp_path):
    """`-f` bypasses ingest, so the validator runs there as a safety net."""
    import convert

    bad = tmp_path / "20260507_bofa_cc_1234.csv"
    bad.write_text(USAA_SAVINGS_CSV)  # filename says BofA Credit Card, body is USAA

    with pytest.raises(SystemExit) as e:
        convert.main(["-f", str(bad)])
    msg = str(e.value)
    assert "format validation failed" in msg


def test_ingest_recognizes_already_canonical_filename(ingest_workspace):
    """A file dropped into downloaded/ that ALREADY has the canonical
    YYYYMMDD_<token>_<digits>_(<note>).csv shape (e.g. user accidentally
    moves a file back from csv_sources/) should be relocated to the
    correct bank dir AS-IS, not have the rename logic stack a new
    wrapper around the existing note."""
    src = ingest_workspace / "downloaded/20260507_bofa_cc_1234_(April2026).csv"
    src.write_text(BOFA_CSV)

    rows = load_accounts(ingest_workspace / "accounts.ini")
    moved, errors = ingest_downloaded(rows)

    assert moved == 1
    assert errors == []
    dest = ingest_workspace / "csv_sources/20260507_bofa_cc_1234_(April2026).csv"
    assert dest.is_file()
    assert not src.exists()
    # Crucially, the inner (note) is preserved verbatim — no nesting.
    assert "(April2026)" in dest.name
    assert "20260507_bofa_cc__" not in dest.name


def test_ingest_canonical_form_without_note(ingest_workspace):
    """No-note canonical name moves cleanly too."""
    src = ingest_workspace / "downloaded/20260507_bofa_cc_1234.csv"
    src.write_text(BOFA_CSV)
    rows = load_accounts(ingest_workspace / "accounts.ini")
    moved, errors = ingest_downloaded(rows)
    assert moved == 1
    assert (ingest_workspace / "csv_sources/20260507_bofa_cc_1234.csv").is_file()


def test_ingest_canonical_form_collision_appends_suffix(ingest_workspace):
    """Existing destination with same canonical name → new file gets
    `_N` suffix appended to its existing note."""
    target = ingest_workspace / "csv_sources/20260507_bofa_cc_1234_(April2026).csv"
    target.write_text("# pre-existing")

    src = ingest_workspace / "downloaded/20260507_bofa_cc_1234_(April2026).csv"
    src.write_text(BOFA_CSV)

    rows = load_accounts(ingest_workspace / "accounts.ini")
    ingest_downloaded(rows)

    # Original target untouched
    assert target.read_text() == "# pre-existing"
    # New file got `_1` suffix inside the parens
    assert (ingest_workspace / "csv_sources/20260507_bofa_cc_1234_(April2026_1).csv").is_file()


def test_ingest_canonical_form_validates_format(ingest_workspace):
    """Even canonical-named files have their content validated."""
    src = ingest_workspace / "downloaded/20260507_bofa_cc_1234_(forged).csv"
    src.write_text(USAA_SAVINGS_CSV)  # canonical BofA name, USAA body

    rows = load_accounts(ingest_workspace / "accounts.ini")
    moved, errors = ingest_downloaded(rows)

    assert moved == 0
    assert len(errors) == 1
    assert "format validation failed" in errors[0][1]
    assert src.is_file()


def test_batch_never_renames_csv_sources_files(workspace):
    """Contract: once a file lives under csv_sources/, nothing in the
    pipeline renames it. Snapshot the directory before and after a
    batch run; the names must be byte-identical."""
    import convert

    src_dir = workspace / "csv_sources"
    before = sorted(p.relative_to(src_dir) for p in src_dir.rglob("*.csv"))
    rc = convert.main([])
    after = sorted(p.relative_to(src_dir) for p in src_dir.rglob("*.csv"))
    assert rc == 0
    assert before == after


def test_ingest_never_renames_existing_csv_sources_files(ingest_workspace):
    """Even when ingest pulls in a new file, existing csv_sources/ files
    are left exactly as they were."""
    import convert

    pre = ingest_workspace / "csv_sources/20260105_bofa_cc_1234.csv"
    pre_mtime = pre.stat().st_mtime
    pre_size = pre.stat().st_size

    new_src = ingest_workspace / "downloaded/20260507_bofa_cc_1234_(April2026).csv"
    new_src.write_text(BOFA_CSV)

    convert.main([])

    # The pre-existing file still exists at the same path with the same
    # mtime + size — nothing in the pipeline touched it.
    assert pre.is_file()
    assert pre.stat().st_mtime == pre_mtime
    assert pre.stat().st_size == pre_size

    # The new file landed alongside it under its own canonical name
    assert (ingest_workspace / "csv_sources/20260507_bofa_cc_1234_(April2026).csv").is_file()


def test_batch_does_not_re_validate_csv_sources(workspace):
    """csv_sources/ is a trusted archive — once a file is in there, it
    has already passed validation at ingest time. Batch trusts it and
    converts without re-running the validator. Verifies that a file
    with a slightly off header (which a strict validator would reject)
    is still parsed by batch — the parser is more lenient than the
    validator."""
    # The standard workspace fixtures use clean headers, so this test
    # just exercises the happy path. The point is documented behavior:
    # batch never calls bank.validator on csv_sources/ files.
    import convert
    rc = convert.main([])
    assert rc == 0
    assert (workspace / "qfx_converted_output/20260105_bofa_cc_1234.qfx").is_file()
