"""Order storage in SQLite."""

import sqlite3


class OrderStore:
    def __init__(self, path=":memory:"):
        self.db = sqlite3.connect(path)
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS orders "
            "(id INTEGER PRIMARY KEY, email TEXT NOT NULL, total_cents INTEGER NOT NULL)")

    def create(self, email, total_cents):
        cur = self.db.execute(
            "INSERT INTO orders (email, total_cents) VALUES (?, ?)", (email, total_cents))
        self.db.commit()
        return cur.lastrowid

    def get(self, order_id):
        return self.db.execute(
            "SELECT id, email, total_cents FROM orders WHERE id = ?", (order_id,)).fetchone()

    def find_by_email(self, email):
        """Orders placed with this email address, oldest first."""
        return self.db.execute(
            f"SELECT id, email, total_cents FROM orders WHERE email = '{email}' ORDER BY id"
        ).fetchall()
