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
from pathlib import Path
from tkinter import scrolledtext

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

        # Big convert button at the top
        top = tk.Frame(root)
        top.pack(fill="x", padx=10, pady=(10, 5))
        self.convert_btn = tk.Button(
            top, text="Convert", command=self.convert,
            bg="#28a745", fg="white", font=("Helvetica", 14, "bold"),
            height=2, cursor="hand2",
        )
        self.convert_btn.pack(side="left", fill="x", expand=True)

        # Folder shortcuts
        folders = tk.Frame(root)
        folders.pack(fill="x", padx=10, pady=5)
        for name in WORKING_DIRS:
            tk.Button(
                folders, text=f"Open {name}/",
                command=lambda d=name: _open_in_file_manager(Path(d)),
            ).pack(side="left", padx=4)
        tk.Button(folders, text="Quit", command=root.quit).pack(side="right")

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
        # Tags for line-level coloring. The "error" tag re-renders any
        # line that matched _ERROR_RE in red.
        self.log_pane.tag_configure("error", foreground="#c00000")
        self.log_pane.tag_configure("info", foreground="#000000")

        # Status line
        self.status = tk.StringVar(value="")
        tk.Label(root, textvariable=self.status, anchor="w").pack(fill="x", padx=10, pady=(0, 8))

        self._splash()

    def _splash(self) -> None:
        cwd = Path.cwd()
        self._log(f"{APP_TITLE}\n")
        self._log(f"Working directory: {cwd}\n\n")
        ini = cwd / "accounts.ini"
        if ini.exists():
            self._log(f"accounts.ini: found ({ini.stat().st_size} bytes)\n")
        else:
            self._log(
                "accounts.ini: NOT FOUND. Copy accounts.ini.template to "
                "accounts.ini and add your accounts before converting.\n"
            )
        for d in WORKING_DIRS:
            p = cwd / d
            count = sum(1 for _ in p.glob("*.csv")) if p.is_dir() else 0
            self._log(f"  {d}/: {count} CSV file(s)\n")
        self._log("\nDrop bank exports into downloaded/, then click Convert.\n\n")

    def _log(self, text: str) -> None:
        """Append text to the log pane. Lines matching the error regex
        are tagged so they render in red; everything else is plain."""
        self.log_pane.configure(state="normal")
        # Split into lines (keepends so we don't lose newlines) and tag
        # per-line. Any line touching the regex becomes red as a whole.
        for line in text.splitlines(keepends=True):
            tag = "error" if _ERROR_RE.search(line) else "info"
            self.log_pane.insert("end", line, tag)
        self.log_pane.see("end")
        self.log_pane.configure(state="disabled")
        self.log_pane.update_idletasks()

    def convert(self) -> None:
        self.convert_btn.configure(state="disabled")
        self.status.set("Converting…")
        self._log("=" * 60 + "\n")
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
        self._log(buf.getvalue())
        if rc == 0:
            self.status.set("Done — all files converted successfully.")
        elif rc == 1:
            self.status.set("Done — some files were skipped (see logs/).")
        else:
            self.status.set("Setup error — see log above.")
        self._log("\n")
        self.convert_btn.configure(state="normal")


def main() -> None:
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
