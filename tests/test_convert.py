"""Integration tests for convert.py CLI.

Covers all three modes (batch / -a / -f), filename-token convention,
strict matching, and the continue-on-error log file behavior."""

from __future__ import annotations

from pathlib import Path

import pytest

import convert
from conftest import BOFA_CSV


# --- happy paths -------------------------------------------------------------

def test_list_banks_exits_zero(workspace, capsys):
    rc = convert.main(["--list"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "bofa-credit" in out
    assert "usaa-savings" in out
    assert "usaa-checking" in out


def test_batch_writes_mirrored_outputs(workspace):
    rc = convert.main([])
    assert rc == 0
    assert (workspace / "qfx_converted_output/20260105_bofa_cc_1234.qfx").is_file()
    assert (workspace / "qfx_converted_output/20260205_usaa_sa_5678.qfx").is_file()
    assert (workspace / "qfx_converted_output/20260305_usaa_ca_9999.qfx").is_file()


def test_batch_writes_no_log_file_on_success(workspace):
    convert.main([])
    logs = workspace / "logs"
    # logs/ is created lazily — should NOT exist after a clean run
    assert not logs.exists()


def test_f_writes_output_next_to_input(workspace, tmp_path):
    """A CSV outside csv_sources/ writes its .qfx next to itself."""
    src = tmp_path / "elsewhere"
    src.mkdir()
    csv = src / "20260507_bofa_cc_1234.csv"
    csv.write_text(BOFA_CSV)
    rc = convert.main(["-f", str(csv)])
    assert rc == 0
    assert (src / "20260507_bofa_cc_1234.qfx").is_file()


def test_f_filename_full_account_number_works(workspace, tmp_path):
    src = tmp_path / "anywhere"
    src.mkdir()
    csv = src / "20260507_bofa_cc_4000111122221234.csv"
    csv.write_text(BOFA_CSV)
    rc = convert.main(["-f", str(csv)])
    assert rc == 0
    assert (src / "20260507_bofa_cc_4000111122221234.qfx").is_file()


def test_f_canonical_token_works(workspace, tmp_path):
    """Full canonical token (`credit-card`) and short alias (`cc`) both resolve."""
    csv = tmp_path / "20260507_bofa_credit-card_1234.csv"
    csv.write_text(BOFA_CSV)
    rc = convert.main(["-f", str(csv)])
    assert rc == 0


def test_f_postfix_note_preserved_in_output(workspace, tmp_path):
    """Optional `_(<note>)` postfix flows through to the output filename."""
    csv = tmp_path / "20260507_bofa_cc_1234_(current).csv"
    csv.write_text(BOFA_CSV)
    rc = convert.main(["-f", str(csv)])
    assert rc == 0
    assert (tmp_path / "20260507_bofa_cc_1234_(current).qfx").is_file()


def test_f_postfix_with_arbitrary_text(workspace, tmp_path):
    """Note can contain hyphens/spaces/anything except `)`."""
    csv = tmp_path / "20260507_bofa_cc_1234_(30-60-days-back).csv"
    csv.write_text(BOFA_CSV)
    rc = convert.main(["-f", str(csv)])
    assert rc == 0
    assert (tmp_path / "20260507_bofa_cc_1234_(30-60-days-back).qfx").is_file()


def test_f_filename_without_date_prefix_rejected(workspace, tmp_path):
    """The convention requires an 8-digit date prefix. Files without one
    must be rejected, even if they otherwise look like the right shape."""
    csv = tmp_path / "currentTransaction_cc_1234.csv"
    csv.write_text(BOFA_CSV)
    with pytest.raises(SystemExit) as e:
        convert.main(["-f", str(csv)])
    assert "YYYYMMDD" in str(e.value) or "8-digit date" in str(e.value)


def test_f_filename_with_short_date_prefix_rejected(workspace, tmp_path):
    """7-digit or 9-digit prefixes are rejected — only exactly 8."""
    csv = tmp_path / "2026057_cc_1234.csv"  # 7 digits
    csv.write_text(BOFA_CSV)
    with pytest.raises(SystemExit) as e:
        convert.main(["-f", str(csv)])
    assert "YYYYMMDD" in str(e.value) or "8-digit date" in str(e.value)


def test_batch_overwrites_existing_qfx(workspace):
    """If a target .qfx already exists from a previous run, batch
    re-processes the source CSV and overwrites the file. No skip-if-
    exists logic — re-running is always idempotent and refreshes the
    output."""
    target = workspace / "qfx_converted_output/20260105_bofa_cc_1234.qfx"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("STALE PLACEHOLDER — should get overwritten")

    rc = convert.main([])
    assert rc == 0
    new = target.read_text()
    assert "STALE PLACEHOLDER" not in new
    assert new.startswith("OFXHEADER:100")


def test_f_overwrites_existing_qfx(workspace, tmp_path):
    """Same overwrite contract for -f mode."""
    src = tmp_path / "20260507_bofa_cc_1234.csv"
    src.write_text(BOFA_CSV)
    out = src.with_suffix(".qfx")
    out.write_text("STALE PLACEHOLDER")

    rc = convert.main(["-f", str(src)])
    assert rc == 0
    assert "STALE PLACEHOLDER" not in out.read_text()
    assert out.read_text().startswith("OFXHEADER:100")


def test_fitid_stable_across_reruns(workspace):
    convert.main([])
    first = (workspace / "qfx_converted_output/20260205_usaa_sa_5678.qfx").read_text()
    convert.main([])
    second = (workspace / "qfx_converted_output/20260205_usaa_sa_5678.qfx").read_text()
    assert _fitids(first) == _fitids(second)


def _fitids(qfx: str) -> list[str]:
    return [ln[len("<FITID>"):] for ln in qfx.splitlines() if ln.startswith("<FITID>")]


# --- continue-on-error: batch mode logs and skips ----------------------------

def test_batch_logs_and_continues_on_bad_filename(workspace):
    """A file with no type token is logged + skipped; siblings still convert."""
    bad = workspace / "csv_sources/no_token_or_digits.csv"
    bad.write_text((workspace / "csv_sources/20260205_usaa_sa_5678.csv").read_text())
    rc = convert.main([])
    assert rc == 1
    # Good files still converted
    assert (workspace / "qfx_converted_output/20260105_bofa_cc_1234.qfx").is_file()
    assert (workspace / "qfx_converted_output/20260205_usaa_sa_5678.qfx").is_file()
    # Log file written
    logs = list((workspace / "logs").glob("*_run_errors.log"))
    assert len(logs) == 1
    text = logs[0].read_text()
    assert "no_token_or_digits.csv" in text
    assert "type token" in text or "convention" in text


def test_batch_logs_unknown_token(workspace):
    """An unrecognised type token (`bogus`) is logged + skipped."""
    bad = workspace / "csv_sources/20260507_usaa_bogus_5678.csv"
    bad.write_text((workspace / "csv_sources/20260205_usaa_sa_5678.csv").read_text())
    rc = convert.main([])
    assert rc == 1
    logs = list((workspace / "logs").glob("*_run_errors.log"))
    assert len(logs) == 1
    assert "bogus" in logs[0].read_text()


def test_batch_logs_unregistered_bank_type_combo(workspace):
    """A filename whose bank/type combination isn't registered in BANKS
    (e.g. `usaa_cc` — there's no USAA Credit Card account type) is
    logged + skipped; everything else converts."""
    bad = workspace / "csv_sources/20260507_usaa_cc_1234.csv"
    bad.write_text(BOFA_CSV)
    rc = convert.main([])
    assert rc == 1
    logs = list((workspace / "logs").glob("*_run_errors.log"))
    assert len(logs) == 1
    text = logs[0].read_text()
    assert "20260507_usaa_cc_1234.csv" in text


def test_batch_logs_account_not_in_ini(workspace):
    """Filename digits don't match any accounts.ini row → logged + skipped."""
    bad = workspace / "csv_sources/20260507_usaa_sa_99999.csv"
    bad.write_text((workspace / "csv_sources/20260205_usaa_sa_5678.csv").read_text())
    rc = convert.main([])
    assert rc == 1
    logs = list((workspace / "logs").glob("*_run_errors.log"))
    text = logs[0].read_text()
    assert "99999" in text


def test_batch_summary_message_to_stdout(workspace, capsys):
    """User asked for the summary on stdout (informational), not stderr."""
    bad = workspace / "csv_sources/20260507_usaa_bogus_5678.csv"
    bad.write_text((workspace / "csv_sources/20260205_usaa_sa_5678.csv").read_text())
    convert.main([])
    captured = capsys.readouterr()
    assert "did not convert" in captured.out
    assert "_run_errors.log" in captured.out


# --- single-file: fail-fast ---------------------------------------------------

def test_f_no_trailing_digits_errors(workspace, tmp_path):
    csv = tmp_path / "no_digits_or_token.csv"
    csv.write_text(BOFA_CSV)
    with pytest.raises(SystemExit) as e:
        convert.main(["-f", str(csv)])
    assert "convention" in str(e.value) or "type token" in str(e.value)


def test_f_unknown_token_errors(workspace, tmp_path):
    csv = tmp_path / "20260507_bogus_1234.csv"
    csv.write_text(BOFA_CSV)
    with pytest.raises(SystemExit) as e:
        convert.main(["-f", str(csv)])
    assert "type token" in str(e.value) or "Allowed" in str(e.value)


def test_f_account_not_in_ini_errors(workspace, tmp_path):
    csv = tmp_path / "20260507_bofa_cc_4321.csv"
    csv.write_text(BOFA_CSV)
    with pytest.raises(SystemExit) as e:
        convert.main(["-f", str(csv)])
    assert "4321" in str(e.value) or "no Credit Card" in str(e.value)


def test_f_wrong_token_for_digits_hints(workspace, tmp_path):
    """Digits 1234 belong to a Credit Card, but filename token says 'sa'.
    Error should hint that those digits match a different account type."""
    csv = tmp_path / "20260507_sa_1234.csv"
    csv.write_text(BOFA_CSV)
    with pytest.raises(SystemExit) as e:
        convert.main(["-f", str(csv)])
    msg = str(e.value)
    assert "Credit Card" in msg or "type token" in msg


def test_batch_multi_statement_files_for_same_account(workspace):
    """Banks often offer multiple overlapping export windows for the same
    account ('current', 'last 30 days', '30-60 days back', etc.). All such
    files convert under batch mode, with the postfix preserved through to
    the output filename."""
    base = workspace / "csv_sources/20260105_bofa_cc_1234.csv"
    body = base.read_text()
    (workspace / "csv_sources/20260507_bofa_cc_1234_(current).csv").write_text(body)
    (workspace / "csv_sources/20260407_bofa_cc_1234_(last-30-days).csv").write_text(body)
    (workspace / "csv_sources/20260307_bofa_cc_1234_(30-60-days-back).csv").write_text(body)
    rc = convert.main([])
    assert rc == 0
    out_dir = workspace / "qfx_converted_output"
    qfxs = sorted(p.name for p in out_dir.glob("20260*_bofa_*.qfx"))
    assert qfxs == [
        "20260105_bofa_cc_1234.qfx",
        "20260307_bofa_cc_1234_(30-60-days-back).qfx",
        "20260407_bofa_cc_1234_(last-30-days).qfx",
        "20260507_bofa_cc_1234_(current).qfx",
    ]


# --- case-insensitive filenames + bank dirs ----------------------------------

def test_uppercase_csv_extension_picked_up(workspace, tmp_path):
    """`.CSV` (uppercase extension) is treated the same as `.csv`."""
    src = tmp_path / "anywhere"
    src.mkdir()
    csv = src / "20260507_bofa_cc_1234.CSV"
    csv.write_text(BOFA_CSV)
    rc = convert.main(["-f", str(csv)])
    assert rc == 0
    # Output preserves the same stem; suffix becomes .qfx (lowercase)
    assert (src / "20260507_bofa_cc_1234.qfx").is_file()


def test_mixed_case_filename_token_resolves(workspace, tmp_path):
    """Type tokens in filenames are case-insensitive."""
    csv = tmp_path / "20260507_bofa_CC_1234.csv"
    csv.write_text(BOFA_CSV)
    rc = convert.main(["-f", str(csv)])
    assert rc == 0


def test_batch_picks_up_uppercase_csv_extension(workspace):
    """Batch mode also accepts .CSV / .Csv files."""
    upper = workspace / "csv_sources/20260507_bofa_cc_1234.CSV"
    upper.write_text((workspace / "csv_sources/20260105_bofa_cc_1234.csv").read_text())
    rc = convert.main([])
    assert rc == 0
    assert (workspace / "qfx_converted_output/20260507_bofa_cc_1234.qfx").is_file()


def test_filename_bank_token_case_insensitive(workspace):
    """Bank tokens in filenames work in any case (`BOFA`, `BofA`, `bofa`)."""
    src = workspace / "csv_sources/20260507_BoFa_cc_1234.csv"
    src.write_text((workspace / "csv_sources/20260105_bofa_cc_1234.csv").read_text())
    rc = convert.main([])
    assert rc == 0
    assert (workspace / "qfx_converted_output/20260507_BoFa_cc_1234.qfx").is_file()


# --- catastrophic ------------------------------------------------------------

def test_batch_missing_accounts_ini_errors(empty_workspace):
    with pytest.raises(SystemExit) as e:
        convert.main([])
    assert "accounts.ini" in str(e.value)


# --- log rotation ------------------------------------------------------------

def test_batch_purges_prior_day_logs(workspace):
    """First batch run of a new day deletes log files from earlier
    dates; same-day logs are kept. New errors during today's run still
    produce a fresh log."""
    from datetime import datetime
    logs = workspace / "logs"
    logs.mkdir()
    today = datetime.now().strftime("%Y%m%d")

    # Three stale logs from prior days + one from today.
    stale_a = logs / "20250101_120000_run_errors.log"
    stale_b = logs / "20251231_235959_run_errors.log"
    stale_c = logs / "20260101_000000_run_errors.log"
    same_day = logs / f"{today}_010101_run_errors.log"
    for f in (stale_a, stale_b, stale_c, same_day):
        f.write_text("placeholder")

    # Run with no errors so no new log is written by the conversion itself
    rc = convert.main([])
    assert rc == 0

    # Stale logs gone; same-day log retained.
    assert not stale_a.exists()
    assert not stale_b.exists()
    assert not stale_c.exists()
    assert same_day.exists()


def test_batch_keeps_all_same_day_logs_across_multiple_runs(workspace):
    """Multiple runs in the same day accumulate logs (purge only removes
    files from prior days, not today's earlier runs)."""
    from datetime import datetime
    logs = workspace / "logs"
    logs.mkdir()
    today = datetime.now().strftime("%Y%m%d")
    older_today = logs / f"{today}_000001_run_errors.log"
    older_today.write_text("from an earlier run today")

    convert.main([])
    assert older_today.exists(), "same-day logs must survive the purge"
