"""The only file that talks to Catalyst."""
import logging
import re

import zcatalyst_sdk
from requests import RequestException
from zcatalyst_sdk.exceptions import CatalystError

from ledger import StoreError

log = logging.getLogger("inventory")

ITEM_COLUMNS = "ROWID, sku, item_name, unit_name, reorder_level"
MOVEMENT_COLUMNS = (
    "ROWID, sku, seq_no, quantity, balance_after, reason, reference_text, request_id"
)


def store_for_request(request):
    # Admin scope: callers use an API key, so there is no Catalyst user whose
    # table permissions could apply. `req` must be a keyword, because the first
    # positional argument of initialize() is an app name.
    try:
        return CatalystStore(zcatalyst_sdk.initialize(req=request, scope="admin"))
    except CatalystError as error:
        log.error("Catalyst SDK did not start: %s", describe(error))
        raise StoreError("Catalyst SDK did not start") from error


def describe(error):
    """Text for the log. str(error) also holds `value`, which can contain tokens."""
    if isinstance(error, CatalystError):
        return f"{error.code} (status {error.status_code}): {error.message}"
    return type(error).__name__


def quote(value):
    """Quote a ZCQL string. Anything outside this list is refused, not escaped."""
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,100}", value):
        raise ValueError("value is not safe to use in a query")
    return f"'{value}'"


class CatalystStore:
    def __init__(self, app):
        self._app = app

    def get_item(self, sku):
        rows = self._query(
            f"SELECT {ITEM_COLUMNS} FROM StockItem WHERE sku = {quote(sku)} LIMIT 1",
            "StockItem",
        )
        return _item(rows[0]) if rows else None

    def list_items(self, after, limit):
        rows = self._query(
            f"SELECT {ITEM_COLUMNS} FROM StockItem WHERE ROWID > {int(after)} "
            f"ORDER BY ROWID ASC LIMIT {int(limit)}",
            "StockItem",
        )
        return [_item(row) for row in rows]

    def insert_item(self, item):
        return _item(self._call(lambda: self._table("StockItem").insert_row(item)))

    def update_item(self, row_id, changes):
        row = {**changes, "ROWID": row_id}
        self._call(lambda: self._table("StockItem").update_row(row))

    def last_movement(self, sku):
        rows = self.list_movements(sku, None, 1)
        return rows[0] if rows else None

    def list_movements(self, sku, before, limit):
        older = f" AND seq_no < {int(before)}" if before is not None else ""
        rows = self._query(
            f"SELECT {MOVEMENT_COLUMNS} FROM StockMovement WHERE sku = {quote(sku)}"
            f"{older} ORDER BY seq_no DESC LIMIT {int(limit)}",
            "StockMovement",
        )
        return [_movement(row) for row in rows]

    def movement_by_request_id(self, request_id):
        rows = self._query(
            f"SELECT {MOVEMENT_COLUMNS} FROM StockMovement "
            f"WHERE request_id = {quote(request_id)} LIMIT 1",
            "StockMovement",
        )
        return _movement(rows[0]) if rows else None

    def insert_movement(self, row):
        return _movement(self._call(lambda: self._table("StockMovement").insert_row(row)))

    def _table(self, name):
        return self._app.datastore().table(name)

    def _query(self, zcql, table):
        rows = self._call(lambda: self._app.zcql().execute_query(zcql))
        return [row[table] for row in rows or []]

    def _call(self, action):
        try:
            return action()
        except (CatalystError, RequestException) as error:
            log.warning("Data Store call failed: %s", describe(error))
            raise StoreError("Data Store call failed") from error


# Numbers can come back as strings, so convert them here once.
def _item(row):
    return {
        "row_id": str(row["ROWID"]),
        "sku": row["sku"],
        "item_name": row["item_name"],
        "unit_name": row["unit_name"],
        "reorder_level": int(row["reorder_level"] or 0),
    }


def _movement(row):
    return {
        "sku": row["sku"],
        "seq_no": int(row["seq_no"]),
        "quantity": int(row["quantity"]),
        "balance_after": int(row["balance_after"]),
        "reason": row["reason"],
        "reference_text": row.get("reference_text") or "",
        "request_id": row["request_id"],
    }
