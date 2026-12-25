"""Stock rules. No Catalyst or FastAPI imports, so this can be tested alone.

Stock is never updated in place. Every change is a new movement row that has the
next sequence number for its SKU and the balance after it. `seq_key` (SKU#number)
is a unique column, so when two requests read the same balance only one of them
can add the next row. The other one gets an error, reads again and retries.
"""
import random
import time

MAX_BALANCE = 1_000_000_000  # fits a Data Store Int (4 bytes)
MAX_ATTEMPTS = 6


class StoreError(Exception):
    """The database call failed, or we do not know whether it worked."""


class ItemNotFound(Exception):
    pass


class ItemExists(Exception):
    pass


class KeyReused(Exception):
    """The idempotency key was already used for a different movement."""


class BalanceOutOfRange(Exception):
    def __init__(self, balance):
        super().__init__(f"balance {balance}")
        self.balance = balance


class TooBusy(Exception):
    """Lost the race for the next sequence number too many times."""


def create_item(store, item):
    if store.get_item(item["sku"]):
        raise ItemExists()
    try:
        return store.insert_item(item)
    except StoreError:
        # Another request may have added the SKU between the check and the insert.
        if store.get_item(item["sku"]):
            raise ItemExists() from None
        raise


def current_stock(store, sku):
    last = store.last_movement(sku)
    return last["balance_after"] if last else 0


def record_movement(store, sku, change, reason, reference, request_id, sleep=time.sleep):
    """Add a movement. Returns (movement, created).

    created is False when request_id was seen before and nothing was added.
    """
    wanted = {
        "sku": sku,
        "quantity": change,
        "reason": reason,
        "reference_text": reference,
    }
    replay = _replay(store, request_id, wanted)
    if replay:
        return replay, False
    if not store.get_item(sku):
        raise ItemNotFound()

    last = store.last_movement(sku)
    for attempt in range(MAX_ATTEMPTS):
        seq = last["seq_no"] + 1 if last else 1
        balance = (last["balance_after"] if last else 0) + change
        if not 0 <= balance <= MAX_BALANCE:
            # The first attempt of this same request may be what used the stock.
            replay = _replay(store, request_id, wanted)
            if replay:
                return replay, False
            raise BalanceOutOfRange(balance - change)
        row = dict(
            wanted,
            seq_no=seq,
            seq_key=f"{sku}#{seq}",
            balance_after=balance,
            request_id=request_id,
        )
        try:
            return store.insert_movement(row), True
        except StoreError:
            # The insert may have worked and only the reply got lost.
            replay = _replay(store, request_id, wanted)
            if replay:
                return replay, False
            newest = store.last_movement(sku)
            if (newest["seq_no"] if newest else 0) < seq:
                raise  # nobody took our number, so this is a real failure
            last = newest
            sleep(random.uniform(0, 0.05 * 2**attempt))
    raise TooBusy()


def _replay(store, request_id, wanted):
    found = store.movement_by_request_id(request_id)
    if not found:
        return None
    if any(found[key] != value for key, value in wanted.items()):
        raise KeyReused()
    return found
