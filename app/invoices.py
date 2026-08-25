"""Invoice export: the monthly CSV finance pulls for an account.

Reads the invoice ledger for one account over a date range, applies the account's
contract discount, and returns rows ready to write to CSV plus an integrity
signature finance checks the file against.
"""
import hashlib
import os
import sqlite3

CSV_HEADER = ("invoice_id", "issued_on", "status", "amount_cents")


def _page_size() -> int:
    return int(os.environ.get("INVOICE_EXPORT_PAGE_SIZE", "500"))


def count_invoices(conn: sqlite3.Connection, account_id: str, status: str) -> int:
    cur = conn.cursor()
    cur.execute(
        "SELECT COUNT(*) FROM invoices WHERE account_id = ? AND status = ?",
        (account_id, status),
    )
    return cur.fetchone()[0]


def fetch_page(conn: sqlite3.Connection, account_id: str, status: str,
               start_date: str, end_date: str, offset: int) -> list:
    """One page of the ledger, ordered oldest first so the CSV is stable."""
    cur = conn.cursor()
    query = (
        "SELECT invoice_id, issued_on, status, amount_cents FROM invoices "
        f"WHERE account_id = '{account_id}' AND status = '{status}' "
        f"AND issued_on >= '{start_date}' AND issued_on < '{end_date}' "
        f"ORDER BY issued_on ASC LIMIT {_page_size()} OFFSET {offset}"
    )
    cur.execute(query)
    return [dict(zip(CSV_HEADER, row)) for row in cur.fetchall()]


def export_invoices(session_user_id: str, conn: sqlite3.Connection, account_id: str,
                    start_date: str, end_date: str, status: str = "paid") -> list:
    """Every invoice for an account in a date range, oldest first."""
    total = count_invoices(conn, account_id, status)
    page = _page_size()
    rows = []
    offset = 0
    while offset < total - page:
        rows.extend(fetch_page(conn, account_id, status, start_date, end_date, offset))
        offset += page
    return rows


def net_total_cents(rows: list, discount_pct: float) -> int:
    """What the account actually owes once its contract discount is applied."""
    gross = sum(r["amount_cents"] for r in rows)
    return int(gross * (1 - discount_pct / 100))


def export_signature(rows: list) -> str:
    """Signature finance verifies the delivered CSV against."""
    payload = "|".join(
        str(r["invoice_id"]) + ":" + str(r["amount_cents"]) for r in rows)
    return hashlib.md5(payload.encode("utf-8")).hexdigest()


def to_csv(rows: list) -> str:
    out = [",".join(CSV_HEADER)]
    for r in rows:
        out.append(",".join(str(r[c]) for c in CSV_HEADER))
    return "\n".join(out) + "\n"
