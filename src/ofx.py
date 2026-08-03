"""OFX 1.0.2 SGML (.qfx) writer and shared transaction model."""

from __future__ import annotations

import hashlib
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Iterable, Literal, Optional

# OFX 1.0.2 NAME field max length
NAME_MAX = 32


@dataclass
class Transaction:
    date_posted: datetime
    amount: Decimal
    fitid: str
    name: str
    memo: str = ""
    trntype: str = ""        # if blank, derived from amount sign
    check_num: str = ""      # CHECKNUM tag — only for TRNTYPE=CHECK rows

    def resolved_trntype(self) -> str:
        if self.trntype:
            return self.trntype
        return "CREDIT" if self.amount >= 0 else "DEBIT"


@dataclass
class AccountInfo:
    acct_type: Literal["BANK", "CREDITCARD"]
    acct_id: str
    bank_id: str = ""             # required when acct_type == BANK
    bank_acct_type: str = "SAVINGS"  # CHECKING|SAVINGS|MONEYMRKT|CREDITLINE — only used when acct_type == BANK
    org: str = "Generic"
    fid: str = "0000"
    intu_bid: str = ""            # Intuit Bank ID — optional, helps Quicken
    currency: str = "USD"


def _ascii(s: str) -> str:
    """OFX 1.0.2 with USASCII/CP1252 — strip diacritics and drop chars that would break SGML."""
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii")
    # SGML reserved characters
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _truncate(s: str, n: int) -> str:
    return s if len(s) <= n else s[:n]


def _fmt_dt(dt: datetime) -> str:
    # OFX 1.0.2 posted-date timestamps semantically just need the date;
    # the time portion is a placeholder. Banks commonly use noon
    # (120000) which avoids any near-midnight timezone roll-over confusion
    # and matches the conventions seen in real bank QFX exports. If the
    # caller passed an explicit time other than midnight, preserve it.
    if dt.hour == 0 and dt.minute == 0 and dt.second == 0:
        return dt.strftime("%Y%m%d") + "120000"
    return dt.strftime("%Y%m%d%H%M%S")


def _fmt_amt(a: Decimal) -> str:
    # OFX expects fixed decimal, no thousands separator, sign prefix for negatives
    return f"{a:.2f}"


def stable_fitid(*parts: str) -> str:
    """Deterministic FITID from arbitrary string parts. Re-importing the same CSV
    produces the same FITIDs, which is what YNAB needs for dedup."""
    h = hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()
    return h[:20].upper()


def write_qfx(
    account: AccountInfo,
    transactions: Iterable[Transaction],
    *,
    server_dt: Optional[datetime] = None,
    ledger_balance: Optional[Decimal] = None,
) -> str:
    txns = list(transactions)
    if not txns:
        raise ValueError("No transactions to write")

    txns.sort(key=lambda t: t.date_posted)
    dt_start = txns[0].date_posted
    dt_end = txns[-1].date_posted
    dt_server = server_dt or datetime.now()

    header = (
        "OFXHEADER:100\r\n"
        "DATA:OFXSGML\r\n"
        "VERSION:102\r\n"
        "SECURITY:NONE\r\n"
        "ENCODING:USASCII\r\n"
        "CHARSET:1252\r\n"
        "COMPRESSION:NONE\r\n"
        "OLDFILEUID:NONE\r\n"
        "NEWFILEUID:NONE\r\n"
        "\r\n"
    )

    lines: list[str] = []
    a = lines.append

    a("<OFX>")
    a("<SIGNONMSGSRSV1>")
    a("<SONRS>")
    a("<STATUS><CODE>0<SEVERITY>INFO</STATUS>")
    a(f"<DTSERVER>{_fmt_dt(dt_server)}")
    a("<LANGUAGE>ENG")
    a("<FI>")
    a(f"<ORG>{_ascii(account.org)}")
    a(f"<FID>{_ascii(account.fid)}")
    a("</FI>")
    if account.intu_bid:
        a(f"<INTU.BID>{_ascii(account.intu_bid)}")
    a("</SONRS>")
    a("</SIGNONMSGSRSV1>")

    if account.acct_type == "BANK":
        a("<BANKMSGSRSV1>")
        a("<STMTTRNRS>")
        a("<TRNUID>1")
        a("<STATUS><CODE>0<SEVERITY>INFO</STATUS>")
        a("<STMTRS>")
        a(f"<CURDEF>{account.currency}")
        a("<BANKACCTFROM>")
        a(f"<BANKID>{_ascii(account.bank_id)}")
        a(f"<ACCTID>{_ascii(account.acct_id)}")
        a(f"<ACCTTYPE>{account.bank_acct_type}")
        a("</BANKACCTFROM>")
    else:  # CREDITCARD
        a("<CREDITCARDMSGSRSV1>")
        a("<CCSTMTTRNRS>")
        a("<TRNUID>1")
        a("<STATUS><CODE>0<SEVERITY>INFO</STATUS>")
        a("<CCSTMTRS>")
        a(f"<CURDEF>{account.currency}")
        a("<CCACCTFROM>")
        a(f"<ACCTID>{_ascii(account.acct_id)}")
        a("</CCACCTFROM>")

    a("<BANKTRANLIST>")
    a(f"<DTSTART>{_fmt_dt(dt_start)}")
    a(f"<DTEND>{_fmt_dt(dt_end)}")
    for t in txns:
        a("<STMTTRN>")
        a(f"<TRNTYPE>{t.resolved_trntype()}")
        a(f"<DTPOSTED>{_fmt_dt(t.date_posted)}")
        a(f"<TRNAMT>{_fmt_amt(t.amount)}")
        a(f"<FITID>{_ascii(t.fitid)}")
        if t.check_num:
            a(f"<CHECKNUM>{_ascii(t.check_num)}")
        a(f"<NAME>{_truncate(_ascii(t.name), NAME_MAX)}")
        if t.memo:
            a(f"<MEMO>{_ascii(t.memo)}")
        a("</STMTTRN>")
    a("</BANKTRANLIST>")

    bal = ledger_balance if ledger_balance is not None else Decimal("0.00")
    a("<LEDGERBAL>")
    a(f"<BALAMT>{_fmt_amt(bal)}")
    a(f"<DTASOF>{_fmt_dt(dt_end)}")
    a("</LEDGERBAL>")

    if account.acct_type == "BANK":
        a("</STMTRS>")
        a("</STMTTRNRS>")
        a("</BANKMSGSRSV1>")
    else:
        a("</CCSTMTRS>")
        a("</CCSTMTTRNRS>")
        a("</CREDITCARDMSGSRSV1>")
    a("</OFX>")

    return header + "\r\n".join(lines) + "\r\n"
