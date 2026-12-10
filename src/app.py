#!/usr/bin/env python3
"""tkinter GUI wrapper around convert.main() — for the Windows portable
build distributed as a single .exe (PyInstaller).

Linux/macOS users typically don't need this; just run `python convert.py`
directly. The GUI exists so a non-CLI user can plug in a thumb drive,
double-click the .exe, drop bank CSVs right next to it, and click
Convert. Fresh .qfx files appear in the same folder; converted CSVs are
kept forever in 1_downloaded_bank_files/ and older QFX runs in
2_qfx_backup_files/ — nothing is ever deleted automatically.
"""

from __future__ import annotations

import io
import os
import re
import subprocess
import sys
import tkinter as tk
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime
from pathlib import Path
from tkinter import messagebox, scrolledtext

# When PyInstaller bundles us into a single .exe, sys.frozen is True and
# the binary unpacks itself somewhere under tempdir. We want all relative
# paths (dropped CSVs, accounts.ini, etc.) to resolve next to the .exe
# the user actually clicked, not the temp unpack dir. sys.executable
# points at the .exe regardless.
if getattr(sys, "frozen", False):
    os.chdir(Path(sys.executable).resolve().parent)

# Defer importing convert until after chdir so its module-level Path
# constants resolve correctly.
import convert  # noqa: E402


APP_TITLE = "Banking CSV to QFX"
ROOT_DIR = Path(".")
ARCHIVE_DIR = Path("1_downloaded_bank_files")
QFX_BACKUP_DIR = Path("2_qfx_backup_files")
ACCOUNTS_INI = Path("accounts.ini")

# Embedded template — written to accounts.ini on first launch if the
# file is missing, so the user can drop the .exe into an empty folder
# and have a working starter setup.
_ACCOUNTS_INI_TEMPLATE = """\
# Add one row per account below the header.
#
# Format: 3 columns separated by commas, tabs, or 2+ spaces.
# Bank and Account Type are case-insensitive and accept aliases.
# Account Number may include spaces / dashes / parens for readability.
#
# Example rows:
#   Bank of America,Credit Card,4111 2222 3333 4444
#   USAA,Savings,9988776655
#   USAA,Checking,12345678
#   USBank,Checking,1234567890
#
# Optional 4th column (Previous Account Number) — for when the bank
# reissues an account under a new number (e.g. card theft). Filenames
# match either number; the QFX keeps the previous number as its account
# id so YNAB doesn't re-import everything as duplicates:
#   Bank of America,Credit Card,5000 6666 7777 8888,4111 2222 3333 4444
#
# Bank aliases:    Bank of America / BofA / BoA / BAC
#                  USAA / USAA FSB
#                  USBank / U.S. Bank / USB
# Type aliases:    Credit Card / cc / credit-card
#                  Checking / ca / chk
#                  Savings / sa / sav
#
Bank,Account Type,Account Number
"""

# Lines matching this pattern are rendered in red in the log pane so
# the user can spot conversion failures at a glance. Informational
# lines like "Skipped N pending rows" or "Done: N converted" are NOT
# errors and aren't highlighted.
_ERROR_RE = re.compile(
    r"(did not convert"
    r"|✗|Problem:|NOTHING was"
    r"|validation failed"
    r"|does not match"
    r"|did not (uniquely )?match"
    r"|\bnot found\b"
    r"|\bfail(ed|ure)?\b"
    r"|\berror\b"
    r"|\bcannot\b"
    r"|wrong (folder|directory)"
    r"|no [a-zA-Z ]+ account with digits)",
    re.IGNORECASE,
)

# ---------- Run-output formatter --------------------------------------------
# convert.main()'s native output is suited to a CLI; in the GUI we parse it
# back into structured data and render a clean per-bank report. Falls back
# to the raw text if the patterns don't match (no harm done).

_REPORT_WIDTH = 60

# A successfully-converted file line, e.g.:
#   "  April2026_1234.csv  →  20260507 - bofa_cc_1234_(April2026_1234).qfx  (76 txns)"
# The canonical tokens are parsed from the OUTPUT path — the source may
# still carry whatever messy name the bank gave it.
_CONVERTED_RE = re.compile(
    r"^\s+.+?\s+→\s+(?:.*/)?(\d{8}) - ([a-zA-Z][a-zA-Z0-9-]*)_([a-zA-Z][a-zA-Z0-9-]*)_(\d+)"
    r"(?:_\((.*)\))?(?:_\d+)?\.qfx\s+\((\d+)\s+txns\)\s*$"
)
# Parser-internal "skipped N pending rows" notice (informational, not an error).
_SKIP_ROWS_RE = re.compile(r"^\[\S+\]\s+Skipped\s+\d+\s+.*\s+rows\s*$")
# Housekeeping notices from the batch prologue (backup sweep, legacy
# migration, log cleanup) — informational, shown as-is in the report.
# One line per pending row, printed under the "Skipped N pending rows" notice.
_PENDING_RE = re.compile(r"^\s+pending:\s+(.+?)\s*$")
# One line per problem file: "  ✗ <file>: <reason>".
_PROBLEM_RE = re.compile(r"^\s+✗\s+(.+?):\s+(.+?)\s*$")
_READY_RE = re.compile(r"^\s+\((\d+) other files? had no problems")
_NOTICE_RE = re.compile(r"^(Migrated|Moved|Cleared|Renamed)\b.+$")
_DONE_RE = re.compile(r"^Done:\s+(\d+)\s+file\(s\)\s+converted,\s+(\d+)\s+transactions\.\s*$")
_FAILED_RE = re.compile(
    r"^(\d+)\s+files?\s+did\s+not\s+convert\b.*?see\s+(\S+)\s*$"
)


def _bank_pretty(token: str) -> str:
    """Map a bank token (bofa/usaa/usbank) to a polished display name.
    Tries an internal display map first (so the GUI can use 'U.S. Bank'
    even though accounts.ini's bank_label may be 'USBank' for matching),
    then the BANKS registry, then the raw token as a final fallback."""
    display = {
        "bofa": "Bank of America",
        "usaa": "USAA",
        "usbank": "U.S. Bank",
    }
    key = token.lower()
    if key in display:
        return display[key]
    from banks import BANKS
    for b in BANKS.values():
        if b.bank_token.lower() == key:
            return b.bank_label
    return token


def _type_pretty(token: str) -> str:
    from banks import resolve_account_type
    return resolve_account_type(token) or token


def _format_run_output(raw: str) -> str:
    """Reformat convert.main()'s captured output into a polished report
    (60-char width, no wrapping). Returns raw text unchanged if nothing
    parseable was found, so output never silently disappears."""
    converted: list[dict] = []
    notices: list[str] = []
    skipped_rows = False
    pending_rows: list[str] = []
    problems: list[tuple[str, str]] = []
    ready = 0
    done: tuple[int, int] | None = None
    failed: tuple[int, str] | None = None

    for line in raw.splitlines():
        if _NOTICE_RE.match(line):
            notices.append(line.strip())
            continue
        m = _CONVERTED_RE.match(line)
        if m:
            d, bank, type_, _digits, note, txns = m.groups()
            converted.append({
                "bank": _bank_pretty(bank),
                "type": _type_pretty(type_),
                "date": f"{d[:4]}-{d[4:6]}-{d[6:8]}",
                "note": (note or "").strip(),
                "txns": int(txns),
            })
            continue
        if _SKIP_ROWS_RE.match(line):
            skipped_rows = True
            continue
        m = _PENDING_RE.match(line)
        if m:
            pending_rows.append(m.group(1))
            continue
        m = _PROBLEM_RE.match(line)
        if m:
            problems.append((m.group(1), m.group(2)))
            continue
        m = _READY_RE.match(line)
        if m:
            ready = int(m.group(1))
            continue
        m = _DONE_RE.match(line)
        if m:
            done = (int(m.group(1)), int(m.group(2)))
            continue
        m = _FAILED_RE.match(line)
        if m:
            failed = (int(m.group(1)), m.group(2))
            continue

    if not converted and not done and not failed:
        return raw  # nothing structured — show raw rather than blank

    width = _REPORT_WIDTH
    lines: list[str] = []
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M")

    lines.append("═" * width)
    lines.append(f" Conversion run · {timestamp}")
    lines.append("═" * width)
    lines.append("")

    for n in notices:
        lines.append(f" ⓘ {n}")
    if notices:
        lines.append("")

    # Group converted files by Bank · Type for a clean per-account view.
    groups: dict[tuple[str, str], list[dict]] = {}
    for c in converted:
        groups.setdefault((c["bank"], c["type"]), []).append(c)

    for (bank, type_), entries in groups.items():
        lines.append(f" ✓ {bank} · {type_}")
        for e in entries:
            label = e["date"] if not e["note"] else f"{e['date']} · {e['note']}"
            txn_str = f"{e['txns']:>5} txns"
            label_w = width - 5 - len(txn_str)  # 5-space lead-in
            if len(label) > label_w:
                label = label[:label_w - 1] + "…"
            lines.append(f"     {label:<{label_w}}{txn_str}")
        lines.append("")

    if skipped_rows and not problems:
        lines.append(" ⓘ Pending/non-posted rows inside the CSVs were")
        lines.append("   skipped (this is normal — they'll appear in")
        lines.append("   future exports once they post):")
        for row in pending_rows:
            lines.append(f"     · {row}")
        lines.append("")

    for name, reason in problems:
        lines.append(f" ✗ {name}")
        lines.append(f"   Problem: {reason}")
        lines.append("")

    lines.append("─" * width)
    if done:
        nf, nt = done
        word = "file" if nf == 1 else "files"
        lines.append(f" Done · {nf} {word} converted · {nt:,} transactions")
    if failed:
        nf, log = failed
        word = "file" if nf == 1 else "files"
        lines.append(f" ⚠ {nf} {word} did not convert")
        if not done:
            lines.append("   NOTHING was converted or moved — no files changed.")
            if ready:
                lines.append(f"   ({ready} other file(s) are fine and waiting.)")
            lines.append("   Fix or remove the file(s) above, then Convert again.")
        lines.append(f"   See {log}")
    lines.append("─" * width)
    lines.append("")

    return "\n".join(lines)


def _count_files(directory: Path, suffix: str) -> int:
    """Case-insensitive count of files with the given suffix."""
    if not directory.is_dir():
        return 0
    return sum(
        1 for p in directory.iterdir()
        if p.is_file() and p.suffix.lower() == suffix
    )


def _converted_count(raw: str) -> int:
    """Number of files convert.main() reported as converted, parsed from
    its 'Done: N file(s) converted, M transactions.' line. 0 if absent."""
    for line in raw.splitlines():
        m = _DONE_RE.match(line)
        if m:
            return int(m.group(1))
    return 0


def _open_in_file_manager(path: Path) -> None:
    """Open the given directory in the OS's native file manager."""
    path.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        os.startfile(str(path))                # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


def _open_for_editing(path: Path) -> None:
    """Open a text file (accounts.ini) in the platform's text editor.
    On Windows this is Notepad explicitly — `.ini` may have no usable
    default app, and os.startfile would then do nothing."""
    if sys.platform == "win32":
        subprocess.Popen(["notepad.exe", str(path)])
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-t", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


# ---------- Dark theme (Monokai) ---------------------------------------------
# One palette for the whole window; the log pane uses it like a terminal,
# with a different colour per kind of line (see App._log).
MONOKAI = {
    "bg":       "#272822",   # log pane background
    "chrome":   "#1e1f1c",   # window background around the pane
    "button":   "#3e3d32",   # neutral button face
    "button_hi": "#57564a",  # neutral button, hovered/pressed
    "fg":       "#f8f8f2",   # normal text
    "comment":  "#75715e",   # dim text: rules, detail rows
    "red":      "#f92672",   # errors
    "orange":   "#fd971f",   # problem details / warnings
    "yellow":   "#e6db74",   # notices
    "green":    "#a6e22e",   # success
    "blue":     "#66d9ef",   # headings
    "purple":   "#ae81ff",   # numbers / file rows
    "select":   "#49483e",   # text selection
}


class App:
    def __init__(self, root: tk.Tk) -> None:
        root.title(APP_TITLE)
        c = MONOKAI
        root.configure(bg=c["chrome"])
        plain_btn = dict(
            bg=c["button"], fg=c["fg"], activebackground=c["button_hi"],
            activeforeground=c["fg"], relief="flat", bd=0,
            highlightthickness=1, highlightbackground=c["comment"],
            cursor="hand2",
        )
        root.geometry("900x580")
        root.minsize(820, 420)

        # First-launch bootstrap: write a starter accounts.ini if it's
        # missing. That's the only setup the app needs — CSVs are
        # dropped right into this folder, and the archive/backup dirs
        # are created on demand by the conversion run itself.
        self._created_accounts_ini = False
        if not ACCOUNTS_INI.exists():
            ACCOUNTS_INI.write_text(_ACCOUNTS_INI_TEMPLATE, encoding="utf-8")
            self._created_accounts_ini = True

        # Toolbar: folder + file shortcuts across the top
        # (only harmless "open" shortcuts live up here — the destructive
        # Delete button sits in the bottom bar, away from the corner where
        # a window's close button is expected).
        folders = tk.Frame(root, bg=c["chrome"])
        folders.pack(fill="x", padx=10, pady=(10, 5))
        top_font = ("Helvetica", 12, "bold")

        def top_button(text: str, colour: str, command) -> None:
            btn = dict(plain_btn, fg=c[colour], activeforeground=c[colour])
            tk.Button(
                folders, text=text, font=top_font, padx=10, pady=4,
                command=command, **btn,
            ).pack(side="left", padx=4)

        top_button("Edit Accounts", "purple", self.edit_accounts)
        top_button("Open Folder", "green",
                   lambda: _open_in_file_manager(Path.cwd()))
        top_button("Open Downloads", "green",
                   lambda: _open_in_file_manager(ARCHIVE_DIR))
        top_button("Open Backups", "green",
                   lambda: _open_in_file_manager(QFX_BACKUP_DIR))
        # QUIT sits where a window's close control is expected.
        tk.Button(
            folders, text="QUIT", command=root.quit,
            bg="#c62828", fg="white", activebackground="#a31f1f",
            activeforeground="white", font=top_font,
            padx=14, pady=4, relief="raised", bd=2, cursor="hand2",
        ).pack(side="right", padx=4)

        # Status line, then the bottom action bar: Delete (red) in the
        # centre, the primary Convert button at the bottom-right.
        # Both are packed BEFORE the log pane so they keep their space
        # when the window is made small.
        bottom = tk.Frame(root, bg=c["chrome"])
        bottom.pack(side="bottom", fill="x", padx=10, pady=(0, 10))
        # Equal-width outer columns keep the middle one truly centred.
        bottom.columnconfigure(0, weight=1, uniform="side")
        bottom.columnconfigure(2, weight=1, uniform="side")
        tk.Button(
            bottom, text="Delete Downloads", command=self.delete_downloads,
            bg="#c62828", fg="white", activebackground="#a31f1f",
            activeforeground="white", font=("Helvetica", 12, "bold"),
            padx=16, pady=6, relief="raised", bd=2, cursor="hand2",
        ).grid(row=0, column=1)
        right = tk.Frame(bottom, bg=c["chrome"])
        right.grid(row=0, column=2, sticky="e")
        self.convert_btn = tk.Button(
            right, text="▶  Convert", command=self.convert,
            bg="#28a745", fg="white", activebackground="#218838",
            activeforeground="white", font=("Helvetica", 13, "bold"),
            padx=28, pady=8, relief="raised", bd=2, cursor="hand2",
        )
        self.convert_btn.pack(side="right")

        self.status = tk.StringVar(value="")
        self.status_label = tk.Label(
            root, textvariable=self.status, anchor="w",
            font=("Helvetica", 11, "bold"), bg=c["chrome"], fg=c["fg"],
        )
        self.status_label.pack(side="bottom", fill="x", padx=12, pady=(0, 6))

        # Log pane — boxed under a labelled frame, errors in red.
        log_frame = tk.LabelFrame(
            root, text="Output log", padx=4, pady=4, font=("Helvetica", 10, "bold"),
            bg=c["chrome"], fg=c["comment"], bd=1, relief="flat",
        )
        log_frame.pack(fill="both", expand=True, padx=10, pady=10)
        self.log_pane = scrolledtext.ScrolledText(
            log_frame, height=20, font=("Consolas", 11), state="disabled",
            relief="flat", borderwidth=0, padx=10, pady=8,
            bg=c["bg"], fg=c["fg"], insertbackground=c["fg"],
            selectbackground=c["select"], selectforeground=c["fg"],
            highlightthickness=1, highlightbackground=c["button"],
            highlightcolor=c["button"],
        )
        self.log_pane.pack(fill="both", expand=True)
        # The scrollbar is a classic Tk widget; colour what the platform
        # lets us (Windows draws its own and ignores most of this).
        try:
            self.log_pane.vbar.configure(
                bg=c["button"], activebackground=c["button_hi"],
                troughcolor=c["chrome"], bd=0, highlightthickness=0,
            )
        except tk.TclError:
            pass
        # One colour per kind of line — see _log() for which is which.
        bold = ("Consolas", 11, "bold")
        tags = self.log_pane.tag_configure
        tags("info", foreground=c["fg"])
        tags("error", foreground=c["red"], font=bold)
        tags("problem", foreground=c["orange"])
        tags("success", foreground=c["green"], font=bold)
        tags("heading", foreground=c["blue"], font=bold)
        tags("rule", foreground=c["comment"])
        tags("notice", foreground=c["yellow"])
        tags("detail", foreground="#a59f85")   # lighter than the rules, still readable
        tags("filerow", foreground=c["purple"])

        self._splash()

    def _splash(self) -> None:
        cwd = Path.cwd()
        self._log(f"{APP_TITLE}\n")
        self._log(f"Working directory: {cwd}\n\n")
        if self._created_accounts_ini:
            self._log(
                "First launch — created starter accounts.ini.\n"
                "Click 'Edit Accounts' above to fill it in with your "
                "bank accounts, save, then drop CSV exports into this "
                "folder (next to the app) and click Convert.\n\n"
            )
        else:
            self._log(f"accounts.ini: found ({ACCOUNTS_INI.stat().st_size} bytes)\n")
            n_csv = _count_files(ROOT_DIR, ".csv")
            n_qfx = _count_files(ROOT_DIR, ".qfx")
            self._log(f"  CSV files waiting to convert: {n_csv}\n")
            self._log(f"  QFX files from the last run:  {n_qfx}\n")
            self._log(
                "\nDrop bank exports into this folder (next to the app), "
                "then click Convert.\nConverted CSVs are kept in "
                f"{ARCHIVE_DIR.name}/; older QFX runs move to "
                f"{QFX_BACKUP_DIR.name}/.\n\n"
            )

    def edit_accounts(self) -> None:
        """Open accounts.ini in a text editor (recreating the starter
        file if it has gone missing). Any failure is shown, not
        swallowed."""
        try:
            if not ACCOUNTS_INI.exists():
                ACCOUNTS_INI.write_text(_ACCOUNTS_INI_TEMPLATE, encoding="utf-8")
            _open_for_editing(ACCOUNTS_INI.resolve())
        except OSError as e:
            messagebox.showerror(
                "Edit Accounts",
                f"Could not open {ACCOUNTS_INI.resolve()} for editing:\n{e}\n\n"
                "Use Open Folder and open accounts.ini with Notepad.",
            )

    def _set_status(self, text: str, kind: str = "info") -> None:
        """Status line under the log, coloured by outcome."""
        colour = {
            "ok": "green", "warn": "orange", "error": "red", "busy": "yellow",
        }.get(kind, "fg")
        self.status.set(text)
        self.status_label.configure(fg=MONOKAI[colour])

    @staticmethod
    def _tag_for(line: str) -> str:
        """Pick the colour tag for one log line:
          rule     ═══ / ─── separators                    (dim)
          heading  "Conversion run · …"                    (blue)
          success  " ✓ bank · type", "Done · …"            (green)
          filerow  the per-file rows under a ✓ group       (purple)
          notice   " ⓘ …" informational notes              (yellow)
          detail   their continuation / "· pending" rows   (dim)
          problem  "Problem: …" reasons, "See <log>"       (orange)
          error    ✗ / ⚠ / anything matching _ERROR_RE     (red)
          info     everything else                         (white)
        """
        stripped = line.lstrip()
        if line.startswith(("═", "─")):
            return "rule"
        if stripped.startswith("Conversion run"):
            return "heading"
        if stripped.startswith(("Problem:", "See ", "Fix or remove", "(")):
            return "problem"
        if stripped.startswith(("✗", "⚠")) or "NOTHING was" in line:
            return "error"
        if stripped.startswith(("✓", "Done · ")):
            return "success"
        if stripped.startswith("ⓘ"):
            return "notice"
        if stripped.startswith("·") or line.startswith("   ") and not line.startswith("     "):
            return "detail"
        if _ERROR_RE.search(line):
            return "error"
        if line.startswith("     ") and stripped.rstrip().endswith("txns"):
            return "filerow"
        return "info"

    def _log(self, text: str) -> None:
        """Append text to the log pane, colouring each line by kind
        (see _tag_for)."""
        self.log_pane.configure(state="normal")
        for line in text.splitlines(keepends=True):
            self.log_pane.insert("end", line, self._tag_for(line))
        self.log_pane.see("end")
        self.log_pane.configure(state="disabled")
        self.log_pane.update_idletasks()

    def delete_downloads(self) -> None:
        """Delete the saved bank CSVs in 1_downloaded_bank_files/ — the
        downloads the app renamed with a date stamp after converting
        them. This is the ONLY place the app deletes bank files, and
        only on an explicit, confirmed click. The generated QFX files
        (root and 2_qfx_backup_files/) and any unconverted CSVs still
        waiting in the root are never touched."""
        title = "Delete Downloads"
        files = (
            sorted(
                f for f in ARCHIVE_DIR.iterdir()
                if f.is_file() and f.suffix.lower() == ".csv"
            )
            if ARCHIVE_DIR.is_dir() else []
        )
        if not files:
            messagebox.showinfo(
                title, f"Nothing to delete — {ARCHIVE_DIR.name}/ is empty.",
            )
            return

        if not messagebox.askyesno(
            title,
            f"Permanently delete {len(files)} saved bank download(s) from "
            f"{ARCHIVE_DIR.name}/?\n\n"
            "These are the original bank CSV files. Once deleted they "
            "cannot be recovered or rebuilt — you would have to download "
            "them from the bank again.\n\n"
            "The QFX files are NOT touched.",
            icon="warning", default="no",
        ):
            return

        deleted = 0
        errors: list[str] = []
        for f in files:
            try:
                f.unlink()
                deleted += 1
            except OSError as e:
                errors.append(f"{f}: {e}")

        self._log(f"\nDeleted {deleted} saved bank download(s) from {ARCHIVE_DIR.name}/.\n")
        for err in errors:
            self._log(f"  ⚠ Could not delete {err}\n")
        self._log("\n")
        self._set_status(
            f"Deleted {deleted} saved download{'s' if deleted != 1 else ''}.",
            "warn" if errors else "info",
        )

    def convert(self) -> None:
        self.convert_btn.configure(state="disabled")
        self._set_status("Converting…", "busy")
        self.status_label.update_idletasks()
        buf = io.StringIO()
        rc = 0
        try:
            with redirect_stdout(buf), redirect_stderr(buf):
                rc = convert.main([])
        except SystemExit as e:
            # A message (not a number) means a setup problem, e.g. a
            # mistake in accounts.ini — nothing was attempted.
            rc = int(e.code) if isinstance(e.code, int) else 2
            buf.write(f"\nError: {e}\n")
        except Exception as e:
            rc = 1
            buf.write(f"\nUnexpected error: {e}\n")
        # Reformat the captured raw output into the polished report.
        raw = buf.getvalue()
        self._log(_format_run_output(raw))
        if rc == 0:
            self._set_status("Done — all files converted successfully.", "ok")
        elif rc == 1:
            if _converted_count(raw) > 0:
                self._set_status("Done — but some files had problems (see above).", "warn")
            else:
                self._set_status("Nothing converted — fix the problems listed above.", "error")
        else:
            self._set_status("Setup error — see log above.", "error")
        self.convert_btn.configure(state="normal")
        # Pop open the folder when something new landed, so the fresh
        # QFX files are right in front of the user for import.
        if rc in (0, 1) and _converted_count(raw) > 0:
            try:
                _open_in_file_manager(Path.cwd())
            except OSError:
                pass  # no file manager available — the log still shows the path


def main() -> None:
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
