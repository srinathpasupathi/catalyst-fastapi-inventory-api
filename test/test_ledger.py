import itertools
from concurrent.futures import ThreadPoolExecutor

import pytest

import ledger
from memory_store import MemoryStore

ITEM = {"sku": "A-1", "item_name": "Bolt", "unit_name": "each", "reorder_level": 5}


@pytest.fixture
def store():
    memory = MemoryStore()
    memory.insert_item(ITEM)
    return memory


def move(store, change, key, sku="A-1", reason="test", sleep=lambda _s: None):
    return ledger.record_movement(store, sku, change, reason, "", key, sleep)


def test_stock_is_the_balance_of_the_last_movement(store):
    assert ledger.current_stock(store, "A-1") == 0
    move(store, 10, "k1")
    move(store, -3, "k2")
    assert ledger.current_stock(store, "A-1") == 7
    assert [m["seq_no"] for m in store.movements] == [1, 2]


def test_stock_cannot_go_below_zero(store):
    move(store, 2, "k1")
    with pytest.raises(ledger.BalanceOutOfRange) as error:
        move(store, -3, "k2")
    assert error.value.balance == 2
    assert len(store.movements) == 1


def test_stock_cannot_pass_the_maximum(store):
    move(store, ledger.MAX_BALANCE, "k1")
    with pytest.raises(ledger.BalanceOutOfRange):
        move(store, 1, "k2")


def test_unknown_sku(store):
    with pytest.raises(ledger.ItemNotFound):
        move(store, 1, "k1", sku="NOPE")


def test_same_key_is_applied_once(store):
    first, created = move(store, 5, "k1")
    again, created_again = move(store, 5, "k1")
    assert (created, created_again) == (True, False)
    assert first["seq_no"] == again["seq_no"] == 1
    assert ledger.current_stock(store, "A-1") == 5


@pytest.mark.parametrize("change,reason", [(6, "test"), (-5, "test"), (5, "other")])
def test_same_key_for_something_else_is_refused(store, change, reason):
    move(store, 5, "k1")
    with pytest.raises(ledger.KeyReused):
        move(store, change, "k1", reason=reason)


def test_same_key_on_another_sku_is_refused(store):
    store.insert_item({**ITEM, "sku": "B-1"})
    move(store, 5, "k1")
    with pytest.raises(ledger.KeyReused):
        move(store, 5, "k1", sku="B-1")


def test_parallel_changes_are_all_counted(store):
    # A client that gets TooBusy repeats the request with the same key.
    def add(number):
        while True:
            try:
                return ledger.record_movement(store, "A-1", 1, "test", "", f"key-{number}")
            except ledger.TooBusy:
                pass

    with ThreadPoolExecutor(16) as pool:
        list(pool.map(add, range(80)))
    assert ledger.current_stock(store, "A-1") == 80
    assert sorted(m["seq_no"] for m in store.movements) == list(range(1, 81))


def test_parallel_withdrawals_do_not_oversell(store):
    move(store, 5, "start")

    def take(number):
        while True:
            try:
                ledger.record_movement(store, "A-1", -1, "test", "", f"key-{number}")
                return True
            except ledger.BalanceOutOfRange:
                return False
            except ledger.TooBusy:
                pass

    with ThreadPoolExecutor(12) as pool:
        results = list(pool.map(take, range(12)))
    assert results.count(True) == 5
    assert ledger.current_stock(store, "A-1") == 0


def test_loser_of_a_race_retries_with_the_new_balance(store):
    move(store, 10, "k1")
    real, raced = store.insert_movement, []

    def insert(row):
        if not raced:
            raced.append(True)
            move(store, -4, "other")
        return real(row)

    store.insert_movement = insert
    movement, _ = move(store, -5, "k2")
    assert (movement["seq_no"], movement["balance_after"]) == (3, 1)


def test_gives_up_after_too_many_lost_races(store):
    real, keys, waits = store.insert_movement, itertools.count(), []

    def insert(row):
        number = row["seq_no"]
        real({**row, "request_id": f"other-{next(keys)}", "seq_key": f"A-1#{number}"})
        return real(row)

    store.insert_movement = insert
    with pytest.raises(ledger.TooBusy):
        move(store, 1, "k1", sleep=waits.append)
    assert len(waits) == ledger.MAX_ATTEMPTS
    assert not store.movement_by_request_id("k1")


def test_lost_reply_does_not_add_the_movement_twice(store):
    real = store.insert_movement

    def insert(row):
        real(row)
        raise ledger.StoreError("timeout after the row was saved")

    store.insert_movement = insert
    movement, created = move(store, 5, "k1")
    assert (movement["balance_after"], created) == (5, False)
    assert len(store.movements) == 1


def test_parallel_copy_of_the_same_request_is_not_out_of_stock(store):
    # The copy takes the last unit after this request checked the key.
    move(store, 1, "start")
    real, copied = store.last_movement, []

    def last_movement(sku):
        if not copied:
            copied.append(True)
            move(store, -1, "k1")
        return real(sku)

    store.last_movement = last_movement
    movement, created = move(store, -1, "k1")
    assert (movement["balance_after"], created) == (0, False)


def test_real_failure_is_not_retried(store):
    calls = []

    def insert(row):
        calls.append(row)
        raise ledger.StoreError("down")

    store.insert_movement = insert
    with pytest.raises(ledger.StoreError):
        move(store, 5, "k1")
    assert len(calls) == 1


def test_item_added_by_someone_else_between_check_and_insert(store):
    real, first = store.get_item, []

    def get_item(sku):
        if not first:
            first.append(True)
            return None
        return real(sku)

    store.get_item = get_item
    with pytest.raises(ledger.ItemExists):
        ledger.create_item(store, ITEM)
    assert len(store.items) == 1
