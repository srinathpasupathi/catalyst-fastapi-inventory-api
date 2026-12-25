"""HTTP layer: auth, validation and status codes."""
import hashlib
import hmac
import os
from typing import Annotated, Any, Literal, Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Path, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints

import ledger

MAX_BODY_BYTES = 16 * 1024
MIN_KEY_LENGTH = 24


def _no_control_characters(value):
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError("must not contain control characters")
    return value


def _text(minimum, maximum):
    return Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=minimum, max_length=maximum),
        AfterValidator(_no_control_characters),
    ]


# SKUs are upper-cased so that "ab-1" and "AB-1" cannot become two items.
SKU_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,49}$"
SkuPath = Annotated[str, Path(pattern=SKU_PATTERN), AfterValidator(str.upper)]
IdempotencyKey = Annotated[
    str, Header(pattern=r"^[A-Za-z0-9_-]{8,100}$"), AfterValidator(str.lower)
]
ReorderLevel = Annotated[int, Field(strict=True, ge=0, le=ledger.MAX_BALANCE)]


class NewItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sku: Annotated[str, Field(pattern=SKU_PATTERN), AfterValidator(str.upper)]
    name: _text(1, 200)
    unit: _text(1, 20) = "each"
    reorder_level: ReorderLevel = 0


class ItemChanges(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Optional[_text(1, 200)] = None
    unit: Optional[_text(1, 20)] = None
    reorder_level: Optional[ReorderLevel] = None


class NewMovement(BaseModel):
    model_config = ConfigDict(extra="forbid")
    direction: Literal["in", "out"]
    quantity: Annotated[int, Field(strict=True, ge=1, le=1_000_000)]
    reason: _text(1, 100)
    reference: _text(0, 100) = ""


def require_api_key(x_api_key: Annotated[Optional[str], Header()] = None):
    # Short keys are ignored, which also covers the placeholder in the example.
    keys = [key.strip() for key in os.getenv("API_KEYS", "").split(",")]
    keys = [key for key in keys if len(key) >= MIN_KEY_LENGTH]
    if not keys:
        raise HTTPException(503, "API_KEYS is not set up")
    given = hashlib.sha256((x_api_key or "").encode()).digest()
    matches = [
        hmac.compare_digest(given, hashlib.sha256(key.encode()).digest()) for key in keys
    ]
    if not any(matches):
        raise HTTPException(401, "Missing or wrong X-API-Key")


class LimitBody:
    """Refuses a large body while it arrives. It counts bytes, because AppSail
    can forward a request in chunks, without a Content-Length header."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] not in ("POST", "PATCH"):
            return await self.app(scope, receive, send)
        body = b""
        more = True
        while more:
            message = await receive()
            if message["type"] != "http.request":
                return None  # the client went away
            body += message.get("body", b"")
            if len(body) > MAX_BODY_BYTES:
                refusal = JSONResponse({"detail": "Body is too large"}, 413)
                return await refusal(scope, receive, send)
            more = message.get("more_body", False)
        whole = [{"type": "http.request", "body": body, "more_body": False}]

        async def replay():
            return whole.pop() if whole else await receive()

        return await self.app(scope, replay, send)


def create_app(get_store):
    """get_store(request) returns the store. Tests pass an in-memory one."""
    # The generated docs pages would be public, so they are off.
    app = FastAPI(title="Inventory API", docs_url=None, redoc_url=None, openapi_url=None)

    # Plain `def` endpoints run in a thread pool, which is what the SDK needs
    # because its calls block. An `async def` here would stall every request.
    def store_dependency(request: Request, _: Annotated[None, Depends(require_api_key)]):
        return get_store(request)

    Store = Annotated[Any, Depends(store_dependency)]

    app.add_middleware(LimitBody)

    def on(error_type, status, message, headers=None):
        @app.exception_handler(error_type)
        async def handle(_request, _error):
            return JSONResponse({"detail": message}, status, headers)

    retry = {"Retry-After": "1"}
    on(ledger.ItemNotFound, 404, "No item with this SKU")
    on(ledger.ItemExists, 409, "An item with this SKU already exists")
    on(ledger.KeyReused, 409, "This Idempotency-Key was used for a different movement")
    on(ledger.TooBusy, 503, "Too many changes to this SKU at once, try again", retry)
    on(ledger.StoreError, 503, "Storage is not available, try again", retry)

    @app.exception_handler(ledger.BalanceOutOfRange)
    async def out_of_range(_request, error):
        return JSONResponse(
            {"detail": "Not possible with the current stock", "stock": error.balance}, 409
        )

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.post("/items", status_code=201)
    def create_item(body: NewItem, store: Store):
        item = ledger.create_item(
            store,
            {
                "sku": body.sku,
                "item_name": body.name,
                "unit_name": body.unit,
                "reorder_level": body.reorder_level,
            },
        )
        return show_item(item, 0)

    @app.get("/items")
    def list_items(
        store: Store,
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
        cursor: Annotated[str, Query(pattern=r"^[0-9]{1,19}$")] = "0",
    ):
        rows = store.list_items(cursor, limit + 1)
        more = len(rows) > limit
        rows = rows[:limit]
        return {
            "items": [show_item(row) for row in rows],
            "next_cursor": rows[-1]["row_id"] if more else None,
        }

    @app.get("/items/{sku}")
    def get_item(sku: SkuPath, store: Store):
        return show_item(find(store, sku), ledger.current_stock(store, sku))

    @app.patch("/items/{sku}")
    def change_item(sku: SkuPath, body: ItemChanges, store: Store):
        columns = {"name": "item_name", "unit": "unit_name", "reorder_level": "reorder_level"}
        changes = {columns[k]: v for k, v in body.model_dump(exclude_none=True).items()}
        if not changes:
            raise HTTPException(422, "Send at least one of name, unit or reorder_level")
        item = find(store, sku)
        store.update_item(item["row_id"], changes)
        return show_item({**item, **changes}, ledger.current_stock(store, sku))

    @app.post("/items/{sku}/movements", status_code=201)
    def add_movement(
        sku: SkuPath,
        body: NewMovement,
        idempotency_key: IdempotencyKey,
        store: Store,
        response: Response,
    ):
        change = body.quantity if body.direction == "in" else -body.quantity
        movement, created = ledger.record_movement(
            store, sku, change, body.reason, body.reference, idempotency_key
        )
        if not created:
            response.status_code = 200
        return show_movement(movement)

    @app.get("/items/{sku}/movements")
    def list_movements(
        sku: SkuPath,
        store: Store,
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
        before: Annotated[Optional[int], Query(ge=1, le=2_147_483_647)] = None,
    ):
        find(store, sku)
        rows = store.list_movements(sku, before, limit + 1)
        more = len(rows) > limit
        rows = rows[:limit]
        return {
            "movements": [show_movement(row) for row in rows],
            "next_before": rows[-1]["seq_no"] if more else None,
        }

    return app


def find(store, sku):
    item = store.get_item(sku)
    if not item:
        raise ledger.ItemNotFound()
    return item


def show_item(item, stock=None):
    shown = {
        "sku": item["sku"],
        "name": item["item_name"],
        "unit": item["unit_name"],
        "reorder_level": item["reorder_level"],
    }
    if stock is not None:
        shown["stock"] = stock
        shown["needs_reorder"] = stock <= item["reorder_level"]
    return shown


def show_movement(movement):
    return {
        "sku": movement["sku"],
        "number": movement["seq_no"],
        "change": movement["quantity"],
        "stock_after": movement["balance_after"],
        "reason": movement["reason"],
        "reference": movement["reference_text"],
    }
