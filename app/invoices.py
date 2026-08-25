"""Invoice export: the monthly CSV finance pulls for an account.

Reads the invoice ledger for one account over a date range, applies the account's
contract discount, and returns rows ready to write to CSV plus an integrity
signature finance checks the file against.
"""
import csv
import hashlib
import hmac
import io
import sqlite3

from app.billing import NotAuthorized
from app.config import Config

CSV_HEADER = ("invoice_id", "issued_on", "status", "amount_cents")


def _page_size() -> int:
    return Config().invoice_export_page_size


def count_invoices(conn: sqlite3.Connection, account_id: str, status: str,
                   start_date: str | None = None, end_date: str | None = None) -> int:
    cur = conn.cursor()
    query = "SELECT COUNT(*) FROM invoices WHERE account_id = ? AND status = ?"
    params = [account_id, status]
    if start_date is not None and end_date is not None:
        query += " AND issued_on >= ? AND issued_on < ?"
        params.extend([start_date, end_date])
    cur.execute(query, params)
    return cur.fetchone()[0]


def fetch_page(conn: sqlite3.Connection, account_id: str, status: str,
               start_date: str, end_date: str, offset: int) -> list:
    """One page of the ledger, ordered oldest first so the CSV is stable."""
    cur = conn.cursor()
    query = (
        "SELECT invoice_id, issued_on, status, amount_cents FROM invoices "
        "WHERE account_id = ? AND status = ? AND issued_on >= ? AND issued_on < ? "
        "ORDER BY issued_on ASC, invoice_id ASC LIMIT ? OFFSET ?"
    )
    page = _page_size()
    cur.execute(query, (account_id, status, start_date, end_date, page, offset))
    return [dict(zip(CSV_HEADER, row)) for row in cur.fetchall()]


def export_invoices(session_user_id: str, conn: sqlite3.Connection, account_id: str,
                    start_date: str, end_date: str, status: str = "paid") -> list:
    """Every invoice for an account in a date range, oldest first."""
    if session_user_id != account_id:
        raise NotAuthorized(f"user {session_user_id} may not export account {account_id}")
    total = count_invoices(conn, account_id, status, start_date, end_date)
    page = _page_size()
    rows = []
    offset = 0
    while offset < total:
        current = fetch_page(conn, account_id, status, start_date, end_date, offset)
        rows.extend(current)
        offset += page
        if len(current) < page:
            break
    return rows


def net_total_cents(rows: list, discount_pct: float) -> int:
    """What the account actually owes once its contract discount is applied."""
    gross = sum(r["amount_cents"] for r in rows)
    return int(gross * (1 - discount_pct / 100))


def export_signature(rows: list) -> str:
    """Signature finance verifies the delivered CSV against."""
    payload = to_csv(rows).encode("utf-8")
    return hmac.new(Config().invoice_export_key.encode("utf-8"), payload,
                    hashlib.sha256).hexdigest()


def to_csv(rows: list) -> str:
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(CSV_HEADER)
    writer.writerows([str(r[c]) for c in CSV_HEADER] for r in rows)
    return buffer.getvalue()
