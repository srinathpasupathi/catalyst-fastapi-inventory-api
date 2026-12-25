import pytest
from fastapi.testclient import TestClient

from api import create_app
from ledger import StoreError
from memory_store import MemoryStore

KEY = "test-key-that-is-long-enough"
OLD_KEY = "older-key-that-is-long-enough"


@pytest.fixture
def store():
    return MemoryStore()


@pytest.fixture
def client(store, monkeypatch):
    monkeypatch.setenv("API_KEYS", f"{KEY}, {OLD_KEY}")
    return TestClient(create_app(lambda _request: store), headers={"X-API-Key": KEY})


def add_item(client, sku="AB-1", **extra):
    return client.post("/items", json={"sku": sku, "name": "Bolt", **extra})


def move(client, key="request-0001", sku="AB-1", **body):
    body = {"direction": "in", "quantity": 5, "reason": "purchase", **body}
    return client.post(
        f"/items/{sku}/movements", json=body, headers={"Idempotency-Key": key}
    )


def test_health_needs_no_key(client):
    assert client.get("/health", headers={"X-API-Key": ""}).json() == {"status": "ok"}


@pytest.mark.parametrize(
    "method,path",
    [
        ("GET", "/items"),
        ("POST", "/items"),
        ("GET", "/items/AB-1"),
        ("PATCH", "/items/AB-1"),
        ("POST", "/items/AB-1/movements"),
        ("GET", "/items/AB-1/movements"),
    ],
)
@pytest.mark.parametrize("key", [None, "", "wrong", KEY + "x"])
def test_every_data_route_needs_the_key(store, client, method, path, key):
    client.headers.pop("X-API-Key")
    headers = {} if key is None else {"X-API-Key": key}
    answer = client.request(method, path, headers=headers, json={})
    assert answer.status_code == 401
    assert store.items == []


def test_a_second_key_works_for_rotation(client):
    assert client.get("/items", headers={"X-API-Key": OLD_KEY}).status_code == 200


@pytest.mark.parametrize("value", [None, "", " , ", "replace-me"])
def test_closed_when_no_real_key_is_set(client, monkeypatch, value):
    monkeypatch.delenv("API_KEYS")
    if value is not None:
        monkeypatch.setenv("API_KEYS", value)
    for given in ("", "replace-me", KEY):
        assert client.get("/items", headers={"X-API-Key": given}).status_code == 503


def test_generated_docs_are_off(client):
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404


def test_create_and_read_item(client):
    answer = add_item(client, sku="ab-1", unit="box", reorder_level=2)
    assert answer.status_code == 201
    assert answer.json() == {
        "sku": "AB-1",
        "name": "Bolt",
        "unit": "box",
        "reorder_level": 2,
        "stock": 0,
        "needs_reorder": True,
    }
    assert client.get("/items/ab-1").json() == answer.json()


def test_duplicate_item_in_other_case_is_refused(client):
    add_item(client)
    assert add_item(client, sku="ab-1").status_code == 409


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"sku": "A' OR 'x'='x", "name": "Bolt"},
        {"sku": "", "name": "Bolt"},
        {"sku": "A" * 51, "name": "Bolt"},
        {"sku": "A\n", "name": "Bolt"},
        {"sku": "A", "name": "   "},
        {"sku": "A", "name": "x" * 201},
        {"sku": "A", "name": "a\u0000b"},
        {"sku": "A", "name": "Bolt", "reorder_level": -1},
        {"sku": "A", "name": "Bolt", "reorder_level": "3"},
        {"sku": "A", "name": "Bolt", "stock": 100},
    ],
)
def test_bad_items_are_refused(client, store, body):
    assert client.post("/items", json=body).status_code == 422
    assert store.items == []


def test_change_item(client):
    add_item(client)
    answer = client.patch("/items/AB-1", json={"name": "Long bolt"})
    assert (answer.json()["name"], answer.json()["unit"]) == ("Long bolt", "each")
    assert client.get("/items/AB-1").json()["name"] == "Long bolt"


def test_change_item_refuses_empty_and_unknown_fields(client):
    add_item(client)
    assert client.patch("/items/AB-1", json={}).status_code == 422
    assert client.patch("/items/AB-1", json={"name": None}).status_code == 422
    assert client.patch("/items/AB-1", json={"sku": "B"}).status_code == 422
    assert client.patch("/items/NOPE", json={"name": "x"}).status_code == 404


def test_movements_change_the_stock(client):
    add_item(client, reorder_level=2)
    first = move(client)
    assert first.status_code == 201
    assert first.json() == {
        "sku": "AB-1",
        "number": 1,
        "change": 5,
        "stock_after": 5,
        "reason": "purchase",
        "reference": "",
    }
    move(client, key="request-0002", direction="out", quantity=4, reason="sale")
    item = client.get("/items/AB-1").json()
    assert (item["stock"], item["needs_reorder"]) == (1, True)


def test_repeated_request_returns_the_first_movement(client, store):
    add_item(client)
    move(client, key="Request-0001")
    again = move(client, key="request-0001")
    assert (again.status_code, again.json()["stock_after"]) == (200, 5)
    assert len(store.movements) == 1
    assert move(client, quantity=6).status_code == 409


def test_not_enough_stock(client):
    add_item(client)
    move(client)
    answer = move(client, key="request-0002", direction="out", quantity=6)
    assert (answer.status_code, answer.json()["stock"]) == (409, 5)


@pytest.mark.parametrize(
    "change",
    [
        {"quantity": 0},
        {"quantity": -1},
        {"quantity": 1.5},
        {"quantity": True},
        {"quantity": 1_000_001},
        {"direction": "sideways"},
        {"reason": ""},
    ],
)
def test_bad_movements_are_refused(client, store, change):
    add_item(client)
    assert move(client, **change).status_code == 422
    assert store.movements == []


@pytest.mark.parametrize("key", ["", "short", "has space 123", "quote'12345", "x" * 101])
def test_bad_idempotency_keys_are_refused(client, key):
    add_item(client)
    assert move(client, key=key).status_code == 422


def test_idempotency_key_is_required(client):
    add_item(client)
    body = {"direction": "in", "quantity": 1, "reason": "purchase"}
    assert client.post("/items/AB-1/movements", json=body).status_code == 422


def test_item_pages(client):
    for number in range(5):
        add_item(client, sku=f"S{number}")
    seen, cursor = [], "0"
    while cursor:
        page = client.get("/items", params={"limit": 2, "cursor": cursor}).json()
        seen.append([item["sku"] for item in page["items"]])
        cursor = page["next_cursor"]
    assert seen == [["S0", "S1"], ["S2", "S3"], ["S4"]]


def test_movement_pages_newest_first(client):
    add_item(client)
    for number in range(4):
        move(client, key=f"request-{number}")
    first = client.get("/items/AB-1/movements", params={"limit": 2}).json()
    assert [m["number"] for m in first["movements"]] == [4, 3]
    second = client.get(
        "/items/AB-1/movements", params={"limit": 2, "before": first["next_before"]}
    ).json()
    assert [m["number"] for m in second["movements"]] == [2, 1]
    assert second["next_before"] is None
    assert client.get("/items/NOPE/movements").status_code == 404


@pytest.mark.parametrize("query", ["limit=0", "limit=101", "cursor=1 OR 1=1", "cursor=-1"])
def test_bad_paging_is_refused(client, query):
    assert client.get(f"/items?{query}").status_code == 422


def test_large_bodies_are_refused(client):
    assert client.post("/items", content=b"x" * 20_000).status_code == 413
    assert client.post("/items", content=iter([b"x" * 9_000] * 2)).status_code == 413


def test_storage_failure_is_503_without_details(client, store):
    def broken(_sku):
        raise StoreError("secret detail")

    store.get_item = broken
    answer = client.get("/items/AB-1")
    assert answer.status_code == 503
    assert answer.headers["Retry-After"] == "1"
    assert "secret" not in answer.text
