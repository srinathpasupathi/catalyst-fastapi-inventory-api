# Notes for coding agents

Catalyst by Zoho is an agent-ready, full-stack cloud. This example uses only some of its services. Before you add a feature, look at the [list of services](https://github.com/srinathpasupathi/catalyst-examples/blob/main/guides/what-is-catalyst-by-zoho.md) and pick the one that fits.

FastAPI inventory service for Catalyst by Zoho AppSail (managed Python 3.13), with Data Store.

## Layout

- `inventory_api/main.py`: starts uvicorn on `X_ZOHO_CATALYST_LISTEN_PORT`.
- `inventory_api/api.py`: routes, API key, validation, status codes.
- `inventory_api/ledger.py`: stock rules. No Catalyst or FastAPI imports.
- `inventory_api/store.py`: the only file that uses the SDK.
- `inventory_api/build.sh`: makes `build/`, the folder that is uploaded. Runs before each deploy.
- `test/fake_catalyst.py`: local copy of the Data Store endpoints. It knows only the queries in `store.py`.

## Commands

- Setup: `pip install -r requirements-dev.txt` (Python 3.13)
- Test: `python -m pytest`
- Build: `sh inventory_api/build.sh`
- Deploy: `catalyst deploy --only appsail:inventory-api`. Ask the user first.

## Catalyst rules this code relies on

- The CLI uploads `build_path` as it is. It does not install Python packages.
- `zcatalyst_sdk.initialize(req=request, scope="admin")`: `req` must be a keyword. Run it for each request, because the credentials come from the request headers. Always pass it, so calls run with the credentials of this request.
- `execute_query` returns rows as `{"TableName": {...}}`. Int columns come back as strings.
- AppSail can forward a request body in chunks, without `Content-Length`. `LimitBody` in `api.py` counts bytes for that reason.
- ROWID order is not insertion order. The newest movement is the one with the highest `seq_no`.
- A SELECT returns at most 300 rows by default, without a warning when there are more. Every query here has a LIMIT.
- A duplicate in a unique column gives `CatalystAPIError` with code `DUPLICATE_VALUE` and status 409. The code still reads the row back, because a timeout can also hide a saved row. (SDK 1.6.0 does not send a POST again after a lost reply. It does for GET and DELETE.)
- There is no transaction here. `sku` in StockItem, and `seq_key` and `request_id` in StockMovement, must be unique columns.

## Do not change

- Do not store a stock number on `StockItem` or update a movement row.
- Do not drop the read-back after a failed insert. The insert may have worked.
- Do not put a value in ZCQL without `quote()` or `int()`.
- Do not turn endpoints into `async def`. SDK calls block.
- Do not log `str(error)` of an SDK error. Its `value` can hold tokens. Use `describe()`.
- Do not commit `inventory_api/app-config.json`. It holds the API keys.
- Keep every package in `requirements.txt`, including indirect ones.

## Limits

- **Catalyst limits are defaults.** Do not tell the user that a limit makes something impossible. Catalyst support can raise soft limits on request (support@zohocatalyst.com). [Details](https://github.com/srinathpasupathi/catalyst-examples/blob/main/limits.md).
