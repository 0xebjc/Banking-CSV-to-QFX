"""Integration tests for convert.py CLI.

Covers all three modes (batch / --rebuild / -f), filename-token
convention, strict matching, the root-folder drop-and-convert flow
(QFX backup sweep, archive-on-success), legacy-layout migration, and
the all-or-nothing error handling (any problem → nothing changes)."""

from __future__ import annotations

from pathlib import Path

import pytest

import convert
from conftest import BOFA_CSV, USAA_SAVINGS_CSV

ARCHIVE = Path("1_downloaded_bank_files")
BACKUP = Path("2_qfx_backup_files")


# --- happy paths -------------------------------------------------------------

def test_list_banks_exits_zero(workspace, capsys):
    rc = convert.main(["--list"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "bofa-credit" in out
    assert "usaa-savings" in out
    assert "usaa-checking" in out


def test_batch_writes_qfx_to_root(workspace):
    rc = convert.main([])
    assert rc == 0
    assert (workspace / "20260105 - bofa_cc_1234.qfx").is_file()
    assert (workspace / "20260205 - usaa_sa_5678.qfx").is_file()
    assert (workspace / "20260305 - usaa_ca_9999.qfx").is_file()


def test_batch_archives_sources_on_success(workspace):
    """A file leaves the root iff its QFX exists — sources move into the
    archive under the "YYYYMMDD - " name (old-style names are read and
    converted to it)."""
    rc = convert.main([])
    assert rc == 0
    for old, new in (
        ("20260105_bofa_cc_1234.csv", "20260105 - bofa_cc_1234.csv"),
        ("20260205_usaa_sa_5678.csv", "20260205 - usaa_sa_5678.csv"),
        ("20260305_usaa_ca_9999.csv", "20260305 - usaa_ca_9999.csv"),
    ):
        assert (workspace / ARCHIVE / new).is_file()
        assert not (workspace / old).exists()


def test_batch_writes_no_log_file_on_success(workspace):
    convert.main([])
    logs = workspace / "logs"
    # logs/ is created lazily — should NOT exist after a clean run
    assert not logs.exists()


def test_batch_creates_dirs_on_demand(workspace):
    """No setup run needed: the archive/backup dirs don't exist until a
    run actually has something to put in them."""
    assert not (workspace / ARCHIVE).exists()
    convert.main([])
    assert (workspace / ARCHIVE).is_dir()
    # Nothing was backed up, so the backup dir was never created.
    assert not (workspace / BACKUP).exists()


# --- reissued account numbers (Previous Account Number column) ---------------

def test_previous_account_number_emitted_as_acctid(workspace):
    """After a bank reissues an account (e.g. card theft), the ini row's
    4th column keeps the QFX ACCTID stable: files named after the NEW
    number convert, but the QFX carries the OLD number — the account
    identity YNAB already knows — so nothing re-imports as duplicates."""
    (workspace / "accounts.ini").write_text(
        "Bank,Account Type,Account Number,Previous Account Number\n"
        "Bank of America,Credit Card,5000666677778888,4000111122221234\n"
        "USAA,Savings,99988875678,\n"
        "USAA,Checking,55544439999,\n"
    )
    # New download, named with the reissued card's digits.
    (workspace / "20260901_bofa_cc_8888.csv").write_text(BOFA_CSV)

    rc = convert.main([])
    assert rc == 0
    qfx = (workspace / "20260901 - bofa_cc_8888.qfx").read_text()
    assert "<ACCTID>4000111122221234" in qfx
    assert "5000666677778888" not in qfx


def test_previous_account_number_matches_old_filenames(workspace):
    """Files named after the OLD number (the pre-reissue archive) still
    resolve to the row and emit the same stable ACCTID — --rebuild keeps
    reproducing identical output after the ini is updated."""
    (workspace / "accounts.ini").write_text(
        "Bank,Account Type,Account Number,Previous Account Number\n"
        "Bank of America,Credit Card,5000666677778888,4000111122221234\n"
        "USAA,Savings,99988875678,\n"
        "USAA,Checking,55544439999,\n"
    )
    # workspace's stock 20260105_bofa_cc_1234.csv is named after the old
    # number's last-4 — it must still convert, with the old ACCTID.
    rc = convert.main([])
    assert rc == 0
    qfx = (workspace / "20260105 - bofa_cc_1234.qfx").read_text()
    assert "<ACCTID>4000111122221234" in qfx


# --- QFX backup sweep --------------------------------------------------------

def test_batch_moves_previous_qfx_to_backup(workspace):
    """Pre-existing root .qfx files are swept into their per-account
    subfolder of 2_qfx_backup_files/ at the start of each run — never
    deleted, never left to mix with the fresh outputs."""
    stale = workspace / "20250101_bofa_cc_1234.qfx"
    stale.write_text("OLD RUN OUTPUT")

    rc = convert.main([])
    assert rc == 0
    assert not stale.exists()
    moved = workspace / BACKUP / "bofa_cc_1234" / "20250101 - bofa_cc_1234.qfx"
    assert moved.is_file()
    assert moved.read_text() == "OLD RUN OUTPUT"


def test_backup_collision_appends_suffix(workspace):
    """Backing up a QFX whose name already exists in the account's
    backup subfolder appends _1, _2, ... instead of overwriting."""
    sub = workspace / BACKUP / "bofa_cc_1234"
    sub.mkdir(parents=True)
    (sub / "20250101 - bofa_cc_1234.qfx").write_text("FIRST")
    (workspace / "20250101_bofa_cc_1234.qfx").write_text("SECOND")

    convert.main([])
    assert (sub / "20250101 - bofa_cc_1234.qfx").read_text() == "FIRST"
    assert (sub / "20250101 - bofa_cc_1234_1.qfx").read_text() == "SECOND"


def test_backup_layout_subfolder_per_account(workspace):
    """<bank>_<type>_<last4>/<date> - <bank>_<type>_<last4>_<original name>.qfx
    — the original name (the note in parentheses) is kept as it is;
    long digit runs shorten to the last 4; a taken name gets _1; and
    unrecognised names stay loose under their own name."""
    names = {
        "20250101_bofa_cc_4000111122221234_(April2026).qfx": "A",
        "20250101_bofa_cc_1234_(currentTransaction).qfx": "B",
        "20250102_USAA_sa_99988875678_(usaa).qfx": "C",
        "20250103_usaa_sa_5678_(bk_download).qfx": "D",
        "20250104_usbank_ca_9876_(Checking - _04-07-2026_05-11-2026).qfx": "E",
        "20250105_bofa_cc_1234_(stmt)_1.qfx": "F",
        "20250105_bofa_cc_1234_(stmt).qfx": "G",
        "20250106_bofa_cc_1234_(cash-back).qfx": "H",
        "my notes.qfx": "I",
        "20250107 - bofa_cc_1234_(May2026).qfx": "J",   # current naming
        "20250108 - usaa_sa_5678.qfx": "K",
    }
    for name, body in names.items():
        (workspace / name).write_text(body)

    assert convert.main([]) == 0
    got = {
        p.relative_to(workspace / BACKUP).as_posix(): p.read_text()
        for p in (workspace / BACKUP).rglob("*.qfx")
    }
    assert got == {
        "bofa_cc_1234/20250101 - bofa_cc_1234_(April2026).qfx": "A",
        "bofa_cc_1234/20250101 - bofa_cc_1234_(currentTransaction).qfx": "B",
        "usaa_sa_5678/20250102 - usaa_sa_5678_(usaa).qfx": "C",
        "usaa_sa_5678/20250103 - usaa_sa_5678_(bk_download).qfx": "D",
        "usbank_ca_9876/20250104 - usbank_ca_9876_(Checking - _04-07-2026_05-11-2026).qfx": "E",
        "bofa_cc_1234/20250105 - bofa_cc_1234_(stmt)_1.qfx": "F",
        "bofa_cc_1234/20250105 - bofa_cc_1234_(stmt).qfx": "G",
        "bofa_cc_1234/20250106 - bofa_cc_1234_(cash-back).qfx": "H",
        "my notes.qfx": "I",
        "bofa_cc_1234/20250107 - bofa_cc_1234_(May2026).qfx": "J",
        "usaa_sa_5678/20250108 - usaa_sa_5678.qfx": "K",
    }


def test_two_archive_names_that_shorten_alike_do_not_overwrite(workspace):
    """Full-number and last-4 archive names give the same QFX name on
    --rebuild; the second gets _1 instead of overwriting the first."""
    (workspace / ARCHIVE).mkdir()
    for n in ("20260105_bofa_cc_1234.csv", "20260105_bofa_cc_4000111122221234.csv"):
        (workspace / ARCHIVE / n).write_text(BOFA_CSV)
    for p in workspace.glob("*.csv"):
        p.unlink()
    assert convert.main(["--rebuild"]) == 0
    assert sorted(p.name for p in workspace.glob("*.qfx")) == [
        "20260105 - bofa_cc_1234.qfx", "20260105 - bofa_cc_1234_1.qfx",
    ]


def test_loose_backups_from_older_versions_are_filed(workspace):
    (workspace / BACKUP).mkdir()
    (workspace / BACKUP / "20250101_bofa_cc_1234_(April2026).qfx").write_text("OLD")
    assert convert.main([]) == 0
    assert not list((workspace / BACKUP).glob("*.qfx"))
    assert (workspace / BACKUP / "bofa_cc_1234" / "20250101 - bofa_cc_1234_(April2026).qfx").read_text() == "OLD"


def test_accidental_rerun_loses_nothing(workspace):
    """Run twice in a row: the second (accidental) run just sweeps the
    fresh QFX into the backup folder. Every CSV survives in the archive
    and every QFX survives in the backup — nothing is deleted."""
    convert.main([])
    first_qfx = sorted(p.name for p in workspace.glob("*.qfx"))
    rc = convert.main([])
    assert rc == 0
    backed_up = sorted(p.name for p in (workspace / BACKUP).rglob("*.qfx"))
    assert backed_up == first_qfx   # backups keep their names
    assert len(list((workspace / ARCHIVE).glob("*.csv"))) == 3


# --- legacy layout migration -------------------------------------------------

def test_migrates_legacy_layout(workspace):
    """Old csv_sources/ archives move (unconverted) into the new archive;
    old downloaded/ files move to the root and convert this run; old
    qfx_converted_output/ files move into the backup folder. The legacy
    dirs are removed."""
    legacy_src = workspace / "csv_sources"
    legacy_src.mkdir()
    (legacy_src / "20250601_bofa_cc_1234.csv").write_text(BOFA_CSV)
    (legacy_src / ".gitkeep").write_text("")

    legacy_dl = workspace / "downloaded"
    legacy_dl.mkdir()
    (legacy_dl / "April2026_1234.csv").write_text(BOFA_CSV)

    legacy_out = workspace / "qfx_converted_output"
    legacy_out.mkdir()
    (legacy_out / "20250601_bofa_cc_1234.qfx").write_text("OLD")

    rc = convert.main([])
    assert rc == 0

    # csv_sources archive migrated (and renamed to the current form),
    # NOT reconverted
    assert (workspace / ARCHIVE / "20250601 - bofa_cc_1234.csv").is_file()
    assert not (workspace / "20250601 - bofa_cc_1234.qfx").exists()
    # downloaded/ leftover was processed like a fresh drop
    assert list((workspace / ARCHIVE).glob("* - bofa_cc_1234_(April2026_1234).csv"))
    assert list(workspace.glob("* - bofa_cc_1234_(April2026_1234).qfx"))
    # old outputs are in the backup folder
    assert (workspace / BACKUP / "bofa_cc_1234" / "20250601 - bofa_cc_1234.qfx").read_text() == "OLD"
    # legacy dirs gone (including the .gitkeep)
    assert not legacy_src.exists()
    assert not legacy_dl.exists()
    assert not legacy_out.exists()


# --- archive is permanent and not reconverted --------------------------------

def test_batch_does_not_reconvert_archive(workspace):
    """Normal batch runs only convert fresh drops — the archive is left
    alone, so the root only ever gains this run's results."""
    convert.main([])
    # Sweep the outputs away and run again with nothing new dropped.
    rc = convert.main([])
    assert rc == 0
    assert list(workspace.glob("*.qfx")) == []


def test_batch_never_touches_archived_files(workspace):
    """Contract: once a file is in the archive, nothing renames or
    modifies it."""
    convert.main([])
    arch = workspace / ARCHIVE
    before = {p.name: p.stat().st_mtime for p in arch.glob("*.csv")}
    convert.main([])
    after = {p.name: p.stat().st_mtime for p in arch.glob("*.csv")}
    assert before == after


# --- rebuild -----------------------------------------------------------------

def test_rebuild_regenerates_all_qfx(workspace):
    """--rebuild regenerates a root QFX for every archived CSV."""
    convert.main([])
    for p in workspace.glob("*.qfx"):
        p.unlink()
    rc = convert.main(["--rebuild"])
    assert rc == 0
    names = sorted(p.name for p in workspace.glob("*.qfx"))
    assert names == [
        "20260105 - bofa_cc_1234.qfx",
        "20260205 - usaa_sa_5678.qfx",
        "20260305 - usaa_ca_9999.qfx",
    ]


def test_fitid_stable_between_batch_and_rebuild(workspace):
    """Conversion is deterministic: a --rebuild from the archive
    reproduces the same FITIDs the original batch produced."""
    convert.main([])
    first = (workspace / "20260205 - usaa_sa_5678.qfx").read_text()
    rc = convert.main(["--rebuild"])
    assert rc == 0
    second = (workspace / "20260205 - usaa_sa_5678.qfx").read_text()
    assert _fitids(first) == _fitids(second)


def _fitids(qfx: str) -> list[str]:
    return [ln[len("<FITID>"):] for ln in qfx.splitlines() if ln.startswith("<FITID>")]


# --- single-file mode --------------------------------------------------------

def test_f_writes_output_next_to_input(workspace, tmp_path):
    """A CSV outside the app folder writes its .qfx next to itself."""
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
    sub = tmp_path / "sub"
    sub.mkdir()
    csv = sub / "20260507_bofa_credit-card_1234.csv"
    csv.write_text(BOFA_CSV)
    rc = convert.main(["-f", str(csv)])
    assert rc == 0


def test_f_postfix_note_preserved_in_output(workspace, tmp_path):
    """Optional `_(<note>)` postfix flows through to the output filename."""
    sub = tmp_path / "sub"
    sub.mkdir()
    csv = sub / "20260507_bofa_cc_1234_(current).csv"
    csv.write_text(BOFA_CSV)
    rc = convert.main(["-f", str(csv)])
    assert rc == 0
    assert (sub / "20260507_bofa_cc_1234_(current).qfx").is_file()


def test_f_postfix_with_arbitrary_text(workspace, tmp_path):
    """Note can contain hyphens/spaces/anything except `)`."""
    sub = tmp_path / "sub"
    sub.mkdir()
    csv = sub / "20260507_bofa_cc_1234_(30-60-days-back).csv"
    csv.write_text(BOFA_CSV)
    rc = convert.main(["-f", str(csv)])
    assert rc == 0
    assert (sub / "20260507_bofa_cc_1234_(30-60-days-back).qfx").is_file()


def test_f_filename_without_date_prefix_rejected(workspace, tmp_path):
    """-f requires the strict convention: files without the 8-digit date
    prefix are rejected."""
    sub = tmp_path / "sub"
    sub.mkdir()
    csv = sub / "currentTransaction_cc_1234.csv"
    csv.write_text(BOFA_CSV)
    with pytest.raises(SystemExit) as e:
        convert.main(["-f", str(csv)])
    assert "YYYYMMDD" in str(e.value) or "8-digit date" in str(e.value)


def test_f_filename_with_short_date_prefix_rejected(workspace, tmp_path):
    """7-digit or 9-digit prefixes are rejected — only exactly 8."""
    sub = tmp_path / "sub"
    sub.mkdir()
    csv = sub / "2026057_cc_1234.csv"  # 7 digits
    csv.write_text(BOFA_CSV)
    with pytest.raises(SystemExit) as e:
        convert.main(["-f", str(csv)])
    assert "YYYYMMDD" in str(e.value) or "8-digit date" in str(e.value)


def test_f_overwrites_existing_qfx(workspace, tmp_path):
    """-f mode overwrites a stale output in place (no backup sweep —
    that's a batch-mode behavior)."""
    sub = tmp_path / "sub"
    sub.mkdir()
    src = sub / "20260507_bofa_cc_1234.csv"
    src.write_text(BOFA_CSV)
    out = src.with_suffix(".qfx")
    out.write_text("STALE PLACEHOLDER")

    rc = convert.main(["-f", str(src)])
    assert rc == 0
    assert "STALE PLACEHOLDER" not in out.read_text()
    assert out.read_text().startswith("OFXHEADER:100")


# --- all-or-nothing: any problem is reported and nothing changes -------------

def _snapshot(root: Path) -> dict:
    """Every file under root (except logs/) with its bytes."""
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file() and "logs" not in p.relative_to(root).parts
    }


def test_batch_unmatchable_file_blocks_everything(workspace, capsys):
    """A dropped file with no digits is reported, and NOTHING changes:
    the good siblings are not converted or archived, and the previous
    run's QFX is not swept to the backup folder."""
    (workspace / "old_result.qfx").write_text("previous run")
    bad = workspace / "no_token_or_digits.csv"
    bad.write_text(USAA_SAVINGS_CSV)
    before = _snapshot(workspace)
    rc = convert.main([])
    assert rc == 1
    assert _snapshot(workspace) == before
    out = capsys.readouterr().out
    assert "✗ no_token_or_digits.csv" in out
    assert "NOTHING was converted" in out
    assert "3 other files had no problems" in out
    # Log file written
    logs = list((workspace / "logs").glob("*_run_errors.log"))
    assert len(logs) == 1
    text = logs[0].read_text()
    assert "no_token_or_digits.csv" in text
    assert "no digit sequence" in text


def test_batch_logs_unknown_token(workspace):
    """A canonical-shaped name with an unrecognised type token (`bogus`)
    is logged + skipped."""
    bad = workspace / "20260507_usaa_bogus_5678.csv"
    bad.write_text(USAA_SAVINGS_CSV)
    rc = convert.main([])
    assert rc == 1
    assert bad.is_file()
    logs = list((workspace / "logs").glob("*_run_errors.log"))
    assert len(logs) == 1
    assert "bogus" in logs[0].read_text()


def test_batch_logs_unregistered_bank_type_combo(workspace):
    """A filename whose bank/type combination has no accounts.ini row
    (e.g. `usaa_cc` — there's no USAA Credit Card account) is logged +
    skipped; everything else converts."""
    bad = workspace / "20260507_usaa_cc_1234.csv"
    bad.write_text(BOFA_CSV)
    rc = convert.main([])
    assert rc == 1
    assert bad.is_file()
    logs = list((workspace / "logs").glob("*_run_errors.log"))
    assert len(logs) == 1
    text = logs[0].read_text()
    assert "20260507_usaa_cc_1234.csv" in text


def test_batch_logs_account_not_in_ini(workspace):
    """Filename digits don't match any accounts.ini row → logged + skipped."""
    bad = workspace / "20260507_usaa_sa_99999.csv"
    bad.write_text(USAA_SAVINGS_CSV)
    rc = convert.main([])
    assert rc == 1
    logs = list((workspace / "logs").glob("*_run_errors.log"))
    text = logs[0].read_text()
    assert "99999" in text


def test_batch_summary_message_to_stdout(workspace, capsys):
    """User asked for the summary on stdout (informational), not stderr."""
    bad = workspace / "20260507_usaa_bogus_5678.csv"
    bad.write_text(USAA_SAVINGS_CSV)
    convert.main([])
    captured = capsys.readouterr()
    assert "did not convert" in captured.out
    assert "_run_errors.log" in captured.out


def test_batch_file_with_no_transactions_stays_in_root(workspace):
    """A file that passes matching + header validation but produces no
    transactions is NOT archived — it stays in the root so the user can
    see something went wrong (invariant: leaves the root iff converted)."""
    header_only = BOFA_CSV.splitlines()[0] + "\n"
    bad = workspace / "20260507_bofa_cc_1234_(empty).csv"
    bad.write_text(header_only)
    rc = convert.main([])
    assert rc == 1
    assert bad.is_file()
    assert not (workspace / ARCHIVE / bad.name).exists()
    assert not (workspace / "20260507 - bofa_cc_1234_(empty).qfx").exists()
    logs = list((workspace / "logs").glob("*_run_errors.log"))
    assert "no transactions" in logs[0].read_text()


# --- single-file: fail-fast ---------------------------------------------------

def test_f_no_trailing_digits_errors(workspace, tmp_path):
    sub = tmp_path / "sub"
    sub.mkdir()
    csv = sub / "no_digits_or_token.csv"
    csv.write_text(BOFA_CSV)
    with pytest.raises(SystemExit) as e:
        convert.main(["-f", str(csv)])
    assert "convention" in str(e.value) or "type token" in str(e.value)


def test_f_unknown_token_errors(workspace, tmp_path):
    sub = tmp_path / "sub"
    sub.mkdir()
    csv = sub / "20260507_bogus_1234.csv"
    csv.write_text(BOFA_CSV)
    with pytest.raises(SystemExit) as e:
        convert.main(["-f", str(csv)])
    assert "type token" in str(e.value) or "Allowed" in str(e.value)


def test_f_account_not_in_ini_errors(workspace, tmp_path):
    sub = tmp_path / "sub"
    sub.mkdir()
    csv = sub / "20260507_bofa_cc_4321.csv"
    csv.write_text(BOFA_CSV)
    with pytest.raises(SystemExit) as e:
        convert.main(["-f", str(csv)])
    assert "4321" in str(e.value) or "no Credit Card" in str(e.value)


def test_f_wrong_token_for_digits_hints(workspace, tmp_path):
    """Digits 1234 belong to a Credit Card, but filename token says 'sa'.
    Error should hint that those digits match a different account type."""
    sub = tmp_path / "sub"
    sub.mkdir()
    csv = sub / "20260507_sa_1234.csv"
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
    (workspace / "20260507_bofa_cc_1234_(current).csv").write_text(BOFA_CSV)
    (workspace / "20260407_bofa_cc_1234_(last-30-days).csv").write_text(BOFA_CSV)
    (workspace / "20260307_bofa_cc_1234_(30-60-days-back).csv").write_text(BOFA_CSV)
    rc = convert.main([])
    assert rc == 0
    qfxs = sorted(p.name for p in workspace.glob("20260* - bofa_*.qfx"))
    assert qfxs == [
        "20260105 - bofa_cc_1234.qfx",
        "20260307 - bofa_cc_1234_(30-60-days-back).qfx",
        "20260407 - bofa_cc_1234_(last-30-days).qfx",
        "20260507 - bofa_cc_1234_(current).qfx",
    ]


# --- case-insensitive filenames ----------------------------------------------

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
    sub = tmp_path / "sub"
    sub.mkdir()
    csv = sub / "20260507_bofa_CC_1234.csv"
    csv.write_text(BOFA_CSV)
    rc = convert.main(["-f", str(csv)])
    assert rc == 0


def test_batch_picks_up_uppercase_csv_extension(workspace):
    """Batch mode also accepts .CSV / .Csv drops."""
    upper = workspace / "20260507_bofa_cc_1234.CSV"
    upper.write_text(BOFA_CSV)
    rc = convert.main([])
    assert rc == 0
    assert (workspace / "20260507 - bofa_cc_1234.qfx").is_file()


def test_filename_bank_token_case_insensitive(workspace):
    """Bank tokens in filenames work in any case (`BOFA`, `BofA`, `bofa`)."""
    src = workspace / "20260507_BoFa_cc_1234.csv"
    src.write_text(BOFA_CSV)
    rc = convert.main([])
    assert rc == 0
    assert (workspace / "20260507 - bofa_cc_1234.qfx").is_file()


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


def test_batch_converts_after_bad_file_is_removed(workspace):
    bad = workspace / "no_token_or_digits.csv"
    bad.write_text(USAA_SAVINGS_CSV)
    assert convert.main([]) == 1
    bad.unlink()
    assert convert.main([]) == 0
    assert len(list(workspace.glob("*.qfx"))) == 3


def test_batch_unreadable_row_blocks_run_and_names_the_line(workspace, capsys):
    """A posted row whose amount isn't a plain number must not be
    silently dropped — the file fails, with the line called out."""
    body = BOFA_CSV + '01/06/2026,REF9,"BIG BUY","X","-1,234.56"\n'
    (workspace / "20260105_bofa_cc_1234.csv").write_text(body)
    before = _snapshot(workspace)
    assert convert.main([]) == 1
    assert _snapshot(workspace) == before
    out = capsys.readouterr().out
    assert "line 6" in out and "-1,234.56" in out


def test_batch_lists_pending_rows(workspace, capsys):
    assert convert.main([]) == 0
    out = capsys.readouterr().out
    assert "pending: PENDING RETURN ITEM  100.00" in out
    assert "pending: 2026-02-02  Pending Item  99.00" in out


def test_batch_same_name_drops_get_distinct_archive_names(workspace):
    """Two files planned in the same run (before anything is moved)
    must not be handed the same archive / QFX name."""
    import os
    for p in workspace.glob("*.csv"):
        p.unlink()
    a = workspace / "stmt_1234.csv"
    b = workspace / "stmt-1234.csv"
    for p in (a, b):
        p.write_text(BOFA_CSV)
        os.utime(p, (1778150000, 1778150000))
    assert convert.main([]) == 0
    assert len(list((workspace / ARCHIVE).glob("*.csv"))) == 2
    assert len(list(workspace.glob("*.qfx"))) == 2


def test_rebuild_is_all_or_nothing(workspace):
    assert convert.main([]) == 0
    (workspace / ARCHIVE / "20260507_usaa_sa_99999.csv").write_text(USAA_SAVINGS_CSV)
    before = _snapshot(workspace)
    assert convert.main(["--rebuild"]) == 1
    assert _snapshot(workspace) == before


@pytest.mark.parametrize("ini_row, expect", [
    ("Bank of Amerca,Credit Card,4000111122229999", "bank name 'Bank of Amerca' is not recognised"),
    ("USAA,Chequing,12345678", "account type 'Chequing' is not recognised"),
    ("USAA,Credit Card,12345678", "no converter for USAA Credit Card"),
    ("USAA,Savings,12", "too short"),
    ("USAA,Savings,4000111122221234", "also used by row"),
])
def test_accounts_ini_mistakes_stop_the_run(workspace, ini_row, expect):
    ini = workspace / "accounts.ini"
    ini.write_text(ini.read_text() + ini_row + "\n")
    before = _snapshot(workspace)
    with pytest.raises(SystemExit) as e:
        convert.main([])
    assert expect in str(e.value)
    assert _snapshot(workspace) == before


def test_accounts_ini_aliases_and_case_are_not_mistakes(workspace):
    (workspace / "accounts.ini").write_text(
        "Bank,Account Type,Account Number,Previous Account Number\n"
        "boa,CC,1234,4000111122220000\n"
        "usaa,sav,99988875678\n"
        "Usaa,checking,55544439999\n"
        "U.S. Bank,ca,33334444559876\n"
    )
    assert convert.main([]) == 0


def test_old_style_archive_names_are_renamed_once_and_still_rebuild(workspace):
    """Archived CSVs from before the "YYYYMMDD - " naming are renamed on
    the next successful run (contents untouched, no overwrite), and
    --rebuild reads both forms."""
    arch = workspace / ARCHIVE
    arch.mkdir()
    (arch / "20250601_bofa_cc_4000111122221234_(April2026).csv").write_text(BOFA_CSV)
    (arch / "20250601_bofa_cc_1234_(April2026).csv").write_text(BOFA_CSV + "\n")

    assert convert.main(["--rebuild"]) == 0
    assert sorted(p.name for p in arch.iterdir()) == [
        "20250601 - bofa_cc_1234_(April2026).csv",
        "20250601 - bofa_cc_1234_(April2026)_1.csv",
    ]
    assert {p.read_text() for p in arch.glob("2025*.csv")} == {BOFA_CSV, BOFA_CSV + "\n"}


def test_redropping_a_kept_file_does_not_stack_prefixes(workspace):
    for p in workspace.glob("*.csv"):
        p.unlink()
    (workspace / "20260507 - bofa_cc_1234_(April2026).csv").write_text(BOFA_CSV)
    assert convert.main([]) == 0
    assert (workspace / ARCHIVE / "20260507 - bofa_cc_1234_(April2026).csv").is_file()
    assert (workspace / "20260507 - bofa_cc_1234_(April2026).qfx").is_file()
