"""In-memory stand-in for CatalystStore, with the same unique columns."""
import itertools
import threading

from ledger import StoreError


class MemoryStore:
    def __init__(self):
        self.items = []
        self.movements = []
        self._ids = itertools.count(1001)
        self._lock = threading.Lock()

    def _insert(self, rows, row, unique):
        with self._lock:
            if any(old[column] == row[column] for old in rows for column in unique):
                raise StoreError("duplicate value")
            rows.append(dict(row))
            return dict(row)

    def get_item(self, sku):
        return next((dict(row) for row in self.items if row["sku"] == sku), None)

    def list_items(self, after, limit):
        rows = [dict(row) for row in self.items if int(row["row_id"]) > int(after)]
        return rows[:limit]

    def insert_item(self, item):
        return self._insert(self.items, {**item, "row_id": str(next(self._ids))}, ["sku"])

    def update_item(self, row_id, changes):
        next(row for row in self.items if row["row_id"] == row_id).update(changes)

    def last_movement(self, sku):
        rows = self.list_movements(sku, None, 1)
        return rows[0] if rows else None

    def list_movements(self, sku, before, limit):
        rows = [
            dict(row)
            for row in list(self.movements)
            if row["sku"] == sku and (before is None or row["seq_no"] < before)
        ]
        return sorted(rows, key=lambda row: -row["seq_no"])[:limit]

    def movement_by_request_id(self, request_id):
        rows = list(self.movements)
        return next((dict(row) for row in rows if row["request_id"] == request_id), None)

    def insert_movement(self, row):
        return self._insert(self.movements, row, ["seq_key", "request_id"])
