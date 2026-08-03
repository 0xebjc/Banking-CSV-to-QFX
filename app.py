#!/usr/bin/env python3
"""tkinter GUI wrapper around convert.main() — for the Windows portable
build distributed as a single .exe (PyInstaller).

Linux/macOS users typically don't need this; just run `python convert.py`
directly. The GUI exists so a non-CLI user can plug in a thumb drive,
double-click the .exe, drop CSVs into downloaded/, and click Convert.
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
# paths (csv_sources/, accounts.ini, etc.) to resolve next to the .exe
# the user actually clicked, not the temp unpack dir. sys.executable
# points at the .exe regardless.
if getattr(sys, "frozen", False):
    os.chdir(Path(sys.executable).resolve().parent)

# Defer importing convert until after chdir so its module-level Path
# constants resolve correctly.
import convert  # noqa: E402


APP_TITLE = "Banking CSV to QFX"
WORKING_DIRS = ("downloaded", "csv_sources", "qfx_converted_output")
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
#   "  csv_sources/20260507_bofa_cc_1234_(April2026).csv  →  qfx_converted_output/...qfx  (76 txns)"
_CONVERTED_RE = re.compile(
    r"^\s+csv_sources/(\d{8})_([a-zA-Z][a-zA-Z0-9-]*)_([a-zA-Z][a-zA-Z0-9-]*)_(\d+)"
    r"(?:_\(([^)]*)\))?\.csv\s+→\s+.+?\s+\((\d+)\s+txns\)\s*$"
)
# Parser-internal "skipped N pending rows" notice (informational, not an error).
_SKIP_ROWS_RE = re.compile(r"^\[\S+\]\s+Skipped\s+\d+\s+.*\s+rows\s*$")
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
    skipped_rows = False
    done: tuple[int, int] | None = None
    failed: tuple[int, str] | None = None

    for line in raw.splitlines():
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

    if skipped_rows:
        lines.append(" ⓘ Pending/non-posted rows inside the CSVs were")
        lines.append("   skipped (this is normal — they'll appear in")
        lines.append("   future exports once they post).")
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
        lines.append(f"   See {log}")
    lines.append("─" * width)
    lines.append("")

    return "\n".join(lines)


def _open_in_file_manager(path: Path) -> None:
    """Open the given directory in the OS's native file manager."""
    path.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        os.startfile(str(path))                # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


class App:
    def __init__(self, root: tk.Tk) -> None:
        root.title(APP_TITLE)
        root.geometry("760x520")

        # First-launch bootstrap: auto-create the working dirs and a
        # starter accounts.ini if any are missing, so the user can drop
        # the .exe into an empty folder and have everything they need.
        for d in WORKING_DIRS:
            Path(d).mkdir(parents=True, exist_ok=True)
        self._created_accounts_ini = False
        if not ACCOUNTS_INI.exists():
            ACCOUNTS_INI.write_text(_ACCOUNTS_INI_TEMPLATE, encoding="utf-8")
            self._created_accounts_ini = True

        # Big convert button at the top
        top = tk.Frame(root)
        top.pack(fill="x", padx=10, pady=(10, 5))
        self.convert_btn = tk.Button(
            top, text="Convert", command=self.convert,
            bg="#28a745", fg="white", font=("Helvetica", 14, "bold"),
            height=2, cursor="hand2",
        )
        self.convert_btn.pack(side="left", fill="x", expand=True)

        # Folder + file shortcuts
        folders = tk.Frame(root)
        folders.pack(fill="x", padx=10, pady=5)
        tk.Button(
            folders, text="Edit accounts.ini",
            command=lambda: _open_in_file_manager(ACCOUNTS_INI),
        ).pack(side="left", padx=4)
        for name in WORKING_DIRS:
            tk.Button(
                folders, text=f"Open {name}/",
                command=lambda d=name: _open_in_file_manager(Path(d)),
            ).pack(side="left", padx=4)
        tk.Button(folders, text="Quit", command=root.quit).pack(side="right")
        tk.Button(
            folders, text="Clear Files",
            command=self.clear_files, fg="#990000", cursor="hand2",
        ).pack(side="right", padx=4)

        # Log pane — boxed under a labelled frame, errors in red.
        log_frame = tk.LabelFrame(
            root, text="Output log", padx=4, pady=4, font=("Helvetica", 10, "bold"),
        )
        log_frame.pack(fill="both", expand=True, padx=10, pady=10)
        self.log_pane = scrolledtext.ScrolledText(
            log_frame, height=20, font=("Consolas", 10), state="disabled",
            relief="sunken", borderwidth=1,
        )
        self.log_pane.pack(fill="both", expand=True)
        # Tags for line-level coloring. error → red, success → green,
        # heading → bold, everything else → default.
        self.log_pane.tag_configure("error", foreground="#c00000")
        self.log_pane.tag_configure("info", foreground="#000000")
        self.log_pane.tag_configure("success", foreground="#0a7a30")
        self.log_pane.tag_configure(
            "heading", font=("Consolas", 10, "bold"), foreground="#222222",
        )

        # Status line
        self.status = tk.StringVar(value="")
        tk.Label(root, textvariable=self.status, anchor="w").pack(fill="x", padx=10, pady=(0, 8))

        self._splash()

    def _splash(self) -> None:
        cwd = Path.cwd()
        self._log(f"{APP_TITLE}\n")
        self._log(f"Working directory: {cwd}\n\n")
        if self._created_accounts_ini:
            self._log(
                "First launch — created starter accounts.ini.\n"
                "Click 'Edit accounts.ini' above to fill it in with your "
                "bank accounts, save, then drop CSV exports into "
                "downloaded/ and click Convert.\n\n"
            )
        else:
            self._log(f"accounts.ini: found ({ACCOUNTS_INI.stat().st_size} bytes)\n")
            for d in WORKING_DIRS:
                p = cwd / d
                count = sum(1 for _ in p.glob("*.csv")) if p.is_dir() else 0
                self._log(f"  {d}/: {count} CSV file(s)\n")
            self._log("\nDrop bank exports into downloaded/, then click Convert.\n\n")

    def _log(self, text: str) -> None:
        """Append text to the log pane. Lines pick a tag per their content:
        - error pattern → red
        - lines starting with " ✓ " or "═══" or "Done · " → success (green)
        - lines starting with "     " then content (file rows) → info
        - everything else → info
        """
        self.log_pane.configure(state="normal")
        for line in text.splitlines(keepends=True):
            stripped = line.lstrip()
            if _ERROR_RE.search(line) or stripped.startswith("⚠"):
                tag = "error"
            elif stripped.startswith("✓") or stripped.startswith("Done · "):
                tag = "success"
            elif line.startswith("═") or line.startswith("─") or stripped.startswith("Conversion run"):
                tag = "heading"
            else:
                tag = "info"
            self.log_pane.insert("end", line, tag)
        self.log_pane.see("end")
        self.log_pane.configure(state="disabled")
        self.log_pane.update_idletasks()

    def clear_files(self) -> None:
        """Delete every CSV in downloaded/ + csv_sources/ and every QFX
        in qfx_converted_output/. Shows a confirmation dialog with
        per-folder counts so it's intentional. Folders themselves and
        accounts.ini are preserved."""
        targets = (
            (Path("downloaded"), "*.csv"),
            (Path("csv_sources"), "*.csv"),
            (Path("qfx_converted_output"), "*.qfx"),
        )
        plan: list[tuple[Path, list[Path]]] = []
        for folder, pattern in targets:
            files = sorted(folder.glob(pattern)) if folder.is_dir() else []
            plan.append((folder, files))

        total = sum(len(files) for _, files in plan)
        if total == 0:
            messagebox.showinfo(
                "Clear Files",
                "Nothing to clear — all three working folders are already empty.",
            )
            return

        message_lines = ["Delete the following files?", ""]
        for folder, files in plan:
            if files:
                message_lines.append(f"   • {len(files)} file(s) in {folder.name}/")
        message_lines += [
            "",
            "Folders, accounts.ini, and logs are kept.",
            "This cannot be undone.",
        ]
        if not messagebox.askyesno(
            "Clear Files", "\n".join(message_lines), icon="warning"
        ):
            return

        deleted = 0
        errors: list[str] = []
        for _, files in plan:
            for f in files:
                try:
                    f.unlink()
                    deleted += 1
                except OSError as e:
                    errors.append(f"{f}: {e}")

        self._log(f"\nCleared {deleted} file(s) from working folders.\n")
        for err in errors:
            self._log(f"  ⚠ Could not delete {err}\n")
        self._log("\n")
        self.status.set(
            f"Cleared {deleted} file{'s' if deleted != 1 else ''}."
        )

    def convert(self) -> None:
        self.convert_btn.configure(state="disabled")
        self.status.set("Converting…")
        buf = io.StringIO()
        rc = 0
        try:
            with redirect_stdout(buf), redirect_stderr(buf):
                rc = convert.main([])
        except SystemExit as e:
            rc = int(e.code) if isinstance(e.code, int) else 1
            buf.write(f"\nError: {e}\n")
        except Exception as e:
            rc = 1
            buf.write(f"\nUnexpected error: {e}\n")
        # Reformat the captured raw output into the polished report.
        self._log(_format_run_output(buf.getvalue()))
        if rc == 0:
            self.status.set("Done — all files converted successfully.")
        elif rc == 1:
            self.status.set("Done — some files were skipped (see logs/).")
        else:
            self.status.set("Setup error — see log above.")
        self.convert_btn.configure(state="normal")


def main() -> None:
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
