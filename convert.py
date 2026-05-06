#!/usr/bin/env python3
"""CLI: convert a bank CSV export to QFX for YNAB / Quicken import.

Usage:
  python convert.py BANK CSV_FILE (-a ACCTID | -f) [options]
  python convert.py --list

Examples (substitute your own values for <account_number> — never commit real numbers):
  python convert.py bofa-credit csv_sources/bofa/credit_card/export.csv -f
  python convert.py usaa-savings csv_sources/usaa/savings/export.csv -a <account_number>
  python convert.py usaa-checking csv_sources/usaa/checking/export.csv -a <account_number> -o out.qfx
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import replace
from pathlib import Path
from typing import Optional

from accounts import resolve_acctid
from banks import BANKS
from ofx import write_qfx


def _list_banks() -> None:
    print("Supported banks:")
    width = max(len(k) for k in BANKS)
    for key, bank in sorted(BANKS.items()):
        print(f"  {key:<{width}}  {bank.display_name}  (csv dir: {bank.csv_dir})")


def _acctid_from_filename(csv_path: Path) -> str:
    m = re.search(r"(\d{3,})(?:\.[^.]+)?$", csv_path.stem + csv_path.suffix)
    if not m:
        raise SystemExit(
            f"--from-filename: no trailing digits found in {csv_path.name!r}; "
            "use -a/--acctid to pass the account number explicitly"
        )
    return m.group(1)


def _default_output(csv_path: Path) -> Path:
    """Mirror csv_sources/<dir>/foo.csv → qfx_converted_output/<dir>/foo.qfx."""
    parts = csv_path.parts
    if "csv_sources" in parts:
        out_parts = tuple(
            "qfx_converted_output" if p == "csv_sources" else p for p in parts
        )
        return Path(*out_parts).with_suffix(".qfx")
    return csv_path.with_suffix(".qfx")


def main(argv: Optional[list[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)

    if "--list" in argv:
        _list_banks()
        return 0

    p = argparse.ArgumentParser(
        prog="convert.py",
        description="Convert bank CSV exports to QFX for YNAB / Quicken import.",
    )
    p.add_argument("bank", choices=sorted(BANKS), metavar="BANK",
                   help="bank preset (use --list to see all)")
    p.add_argument("csv", type=Path, metavar="CSV_FILE", help="path to CSV export")

    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("-a", "--acctid", metavar="ACCTID",
                   help="account number to embed in QFX")
    g.add_argument("-f", "--from-filename", action="store_true",
                   help="extract account number from trailing digits of CSV filename")

    p.add_argument("-b", "--bankid", help="override default routing/bank ID")
    p.add_argument("-o", "--output", type=Path, help="output .qfx path (default: mirror under qfx_converted_output/)")
    p.add_argument("--org", help="override FI ORG")
    p.add_argument("--fid", help="override FI FID")
    p.add_argument("--list", action="store_true", help="list supported banks and exit")

    args = p.parse_args(argv)

    if not args.csv.is_file():
        print(f"error: CSV not found: {args.csv}", file=sys.stderr)
        return 2

    bank = BANKS[args.bank]
    raw_acct = args.acctid or _acctid_from_filename(args.csv)
    acct_id = resolve_acctid(raw_acct, bank.bank_label, bank.account_type_label)

    account = replace(bank.defaults, acct_id=acct_id)
    if args.bankid:
        account = replace(account, bank_id=args.bankid)
    if args.org:
        account = replace(account, org=args.org)
    if args.fid:
        account = replace(account, fid=args.fid)

    txns = bank.parser(args.csv)
    if not txns:
        print(f"error: no transactions parsed from {args.csv}", file=sys.stderr)
        return 1

    output = args.output or _default_output(args.csv)
    output.parent.mkdir(parents=True, exist_ok=True)
    qfx = write_qfx(account, txns)
    output.write_text(qfx, encoding="ascii", newline="")
    print(f"Wrote {len(txns)} transactions → {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
