import sqlite3

from app.invoices import (CSV_HEADER, count_invoices, fetch_page, net_total_cents,
                          to_csv)

ROWS = [
    ("INV-1001", "2026-01-04", "paid", 12000),
    ("INV-1002", "2026-01-19", "paid", 4500),
    ("INV-1003", "2026-02-02", "void", 900),
]


def ledger():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE invoices (invoice_id TEXT, account_id TEXT, "
                 "issued_on TEXT, status TEXT, amount_cents INTEGER)")
    for invoice_id, issued_on, status, cents in ROWS:
        conn.execute("INSERT INTO invoices VALUES (?, ?, ?, ?, ?)",
                     (invoice_id, "acct-7", issued_on, status, cents))
    conn.commit()
    return conn


def test_count_is_per_status():
    conn = ledger()
    assert count_invoices(conn, "acct-7", "paid") == 2
    assert count_invoices(conn, "acct-7", "void") == 1


def test_page_is_oldest_first_and_bounded_by_the_range():
    page = fetch_page(ledger(), "acct-7", "paid", "2026-01-01", "2026-02-01", 0)
    assert [r["invoice_id"] for r in page] == ["INV-1001", "INV-1002"]


def test_discount_is_applied_to_the_gross():
    rows = [{"amount_cents": 10000}, {"amount_cents": 5000}]
    assert net_total_cents(rows, 10) == 13500
    assert net_total_cents(rows, 0) == 15000


def test_csv_has_a_header_and_one_line_per_invoice():
    rows = [dict(zip(CSV_HEADER, ROWS[0]))]
    text = to_csv(rows)
    assert text.splitlines()[0] == ",".join(CSV_HEADER)
    assert text.splitlines()[1].startswith("INV-1001,")
