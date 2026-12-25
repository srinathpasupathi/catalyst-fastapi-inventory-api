"""Starts main.py as AppSail would, with the real SDK and a fake Catalyst."""
import os
import pathlib
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from zcatalyst_sdk.exceptions import CatalystCredentialError

from fake_catalyst import FakeCatalyst
from ledger import StoreError
from store import CatalystStore, quote

KEY = "test-key-that-is-long-enough"
APP = pathlib.Path(__file__).parent.parent / "inventory_api"
# AppSail adds these to every request. The SDK reads the project and token from them.
CATALYST_HEADERS = {
    "X-ZC-ProjectId": "123",
    "X-ZC-Project-Key": "456",
    "X-ZC-Project-Domain": "example.invalid",
    "X-ZC-Environment": "Development",
    "X-ZC-Admin-Cred-Type": "token",
    "X-ZC-Admin-Cred-Token": "admin-token",
    "X-ZC-User-Cred-Type": "token",
    "X-ZC-User-Cred-Token": "user-token",
    "X-ZC-User-Type": "user",
}


@pytest.fixture(scope="module")
def running():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    catalyst = FakeCatalyst()
    process = subprocess.Popen(
        [sys.executable, "-u", "main.py"],
        cwd=APP,
        env={
            **os.environ,
            "API_KEYS": KEY,
            "X_ZOHO_CATALYST_LISTEN_PORT": str(port),
            "X_ZOHO_CATALYST_CONSOLE_URL": catalyst.url,
        },
    )
    client = httpx.Client(
        base_url=f"http://127.0.0.1:{port}",
        headers={"X-API-Key": KEY, **CATALYST_HEADERS},
        timeout=30,
    )
    try:
        for _ in range(100):
            try:
                client.get("/health")
                break
            except httpx.ConnectError:
                time.sleep(0.1)
        yield client, catalyst
    finally:
        process.terminate()
        process.wait(10)
        catalyst.shutdown()


def test_listens_on_the_catalyst_port(running):
    assert running[0].get("/health").json() == {"status": "ok"}


def test_whole_flow_through_the_sdk(running):
    client, catalyst = running
    assert client.post("/items", json={"sku": "sdk-1", "name": "Bolt"}).status_code == 201
    assert client.post("/items", json={"sku": "sdk-1", "name": "Bolt"}).status_code == 409
    body = {"direction": "in", "quantity": 7, "reason": "purchase", "reference": "PO 'x'"}
    headers = {"Idempotency-Key": "sdk-request-1"}
    first = client.post("/items/sdk-1/movements", json=body, headers=headers)
    again = client.post("/items/sdk-1/movements", json=body, headers=headers)
    assert (first.status_code, again.status_code) == (201, 200)
    assert first.json() == again.json()
    assert client.patch("/items/sdk-1", json={"reorder_level": 7}).status_code == 200
    item = client.get("/items/SDK-1").json()
    assert (item["stock"], item["reorder_level"], item["needs_reorder"]) == (7, 7, True)
    body = {"direction": "out", "quantity": 2, "reason": "sale"}
    headers = {"Idempotency-Key": "sdk-request-2"}
    client.post("/items/sdk-1/movements", json=body, headers=headers)
    rows = client.get("/items/sdk-1/movements").json()["movements"]
    assert [(row["number"], row["stock_after"]) for row in rows] == [(2, 5), (1, 7)]
    assert client.get("/items").json()["items"][0]["sku"] == "SDK-1"
    # Every call used the admin credential, not the visitor's.
    assert catalyst.requests
    for _method, _path, sent in catalyst.requests:
        assert sent["Authorization"] == "Zoho-oauthtoken admin-token"


def test_a_body_in_chunks_without_content_length(running):
    # AppSail forwards requests like this.
    parts = [b'{"sku":"CHUNK",', b'"name":"Bolt"}']
    headers = {"Content-Type": "application/json"}
    client = running[0]
    assert client.post("/items", content=iter(parts), headers=headers).status_code == 201
    large = iter([b"x" * 9_000] * 2)
    assert client.post("/items", content=large, headers=headers).status_code == 413


def test_parallel_requests_through_the_sdk(running):
    client, _ = running
    client.post("/items", json={"sku": "RACE", "name": "Bolt"})

    def add(number):
        body = {"direction": "in", "quantity": 1, "reason": "purchase"}
        headers = {"Idempotency-Key": f"race-request-{number}"}
        while True:
            answer = client.post("/items/RACE/movements", json=body, headers=headers)
            if answer.status_code != 503:
                return answer.status_code

    with ThreadPoolExecutor(8) as pool:
        assert set(pool.map(add, range(24))) <= {200, 201}
    assert client.get("/items/RACE").json()["stock"] == 24


def test_without_catalyst_headers_the_answer_is_503(running):
    answer = httpx.get(f"{running[0].base_url}/items", headers={"X-API-Key": KEY})
    assert answer.status_code == 503


@pytest.mark.parametrize("value", ["a'b", "a b", "a\\", "", "a\n", None, 5])
def test_unsafe_values_never_reach_a_query(value):
    with pytest.raises(ValueError):
        quote(value)


def test_the_log_leaves_out_the_value_of_an_sdk_error(caplog):
    # When a token request fails, the SDK puts the whole reply in `value`.
    def fail():
        raise CatalystCredentialError("AUTHENTICATION_FAILURE", "no token", "secret-reply")

    with pytest.raises(StoreError):
        CatalystStore(None)._call(fail)
    assert "AUTHENTICATION_FAILURE" in caplog.text
    assert "secret-reply" not in caplog.text
