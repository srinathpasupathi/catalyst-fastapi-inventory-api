# Inventory API with FastAPI on Catalyst by Zoho

A small inventory API for stock items and stock movements, written in Python with FastAPI and hosted on Catalyst by Zoho AppSail.

I work on Catalyst at Zoho. This is my own example, not an official Zoho product.

**About Catalyst by Zoho:** it is an [agent-ready, full-stack cloud](https://catalyst.zoho.com/). One project brings front-end hosting, functions, app hosting, databases, file storage, sign-in, jobs, events and AI services. Coding agents can work with it through [agent skills](https://catalyst.zoho.com/catalyst-agent-skills.html), an [MCP server](https://docs.catalyst.zoho.com/en/ai-toolkit/catalyst-mcp-server/overview/) and a [CLI mode without prompts](https://docs.catalyst.zoho.com/en/ai-toolkit/ni-cli/motivation/).

What it does:

- Creates, lists, reads and changes stock items.
- Records stock going in and out. The stock of an item is the balance after its last movement. No row holds a number that two requests could overwrite.
- Refuses a movement that would take stock below zero.
- Applies a repeated request only once, using an `Idempotency-Key` header.
- Needs an API key on every route except `/health`.

## Status

Tested on 25 December 2026. Commands and answers are in [RESULTS.md](RESULTS.md).

- **Live, in the Development environment:** the build and deploy, every route, wrong and missing keys, bad input, repeated `Idempotency-Key`s, and many movements of one SKU at once. No movement was lost or counted twice.
- **Only locally, with 100 automated tests:** lost replies from Data Store and storage errors. Some of these tests start the real app with the real Python SDK (1.6.0) against a small fake Data Store.
- **Not tested:** the Production environment.

## How it fits together

```
client -- X-API-Key --> AppSail (Python 3.13, FastAPI, uvicorn)
                          api.py     auth, validation, status codes
                          ledger.py  stock rules, retries
                          store.py   Python SDK calls
                            |
                          Data Store: StockItem, StockMovement
```

Two requests can read the same stock at the same time. Both then try to add the next movement, for example `AB-1#8`. That column is unique, so one insert is refused. That request reads the new balance, checks it again and tries `AB-1#9`.

## Quickest way

Clone this repo, open it in Claude Code, Codex or Cursor, and paste the prompt from [PROMPT.md](PROMPT.md).

## Doing it yourself

You need a Catalyst project, the Catalyst CLI (`npm install -g zcatalyst-cli`, then `catalyst login`) and Python 3.13 with pip.

The console and the CLI do different parts:

| Step | Where |
|---|---|
| Create the project | Console |
| Create the two tables and their columns | Console. The CLI has no command for this |
| Link the folder, build and deploy | CLI |
| API key | `app-config.json`, sent by the CLI on deploy |

1. In the console, open Data Store and create two tables. The names have to match exactly.

   `StockItem`

   | Column | Type | Settings |
   |---|---|---|
   | `sku` | Var Char, 50 | **Is Unique**, Is Mandatory |
   | `item_name` | Var Char, 200 | Is Mandatory |
   | `unit_name` | Var Char, 20 | Is Mandatory |
   | `reorder_level` | Int | |

   `StockMovement`

   | Column | Type | Settings |
   |---|---|---|
   | `sku` | Var Char, 50 | Is Mandatory |
   | `seq_no` | Int | Is Mandatory |
   | `seq_key` | Var Char, 100 | **Is Unique**, Is Mandatory |
   | `quantity` | Int | Is Mandatory |
   | `balance_after` | Int | Is Mandatory |
   | `reason` | Var Char, 100 | Is Mandatory |
   | `reference_text` | Var Char, 100 | |
   | `request_id` | Var Char, 100 | **Is Unique**, Is Mandatory |

   Without the unique columns, parallel changes can be lost and a repeated request can count twice.

2. Link the folder to your project. Check afterwards that the content of `catalyst.json` is unchanged. The project ID is in the [General settings](https://docs.catalyst.zoho.com/en/getting-started/set-up-a-catalyst-project/general-settings/) of your project, and the org ID is part of the [console URL](https://docs.catalyst.zoho.com/en/getting-started/catalyst-organizations/).

   ```sh
   catalyst init --org YOUR_ORG_ID -p YOUR_PROJECT_ID -ni
   ```

3. Copy the config and put in an API key. Keys shorter than 24 characters are ignored.

   ```sh
   cp inventory_api/app-config.example.json inventory_api/app-config.json
   openssl rand -hex 32
   ```

   Set `API_KEYS` in `app-config.json` to that value. To change keys without downtime, put the old and new one there with a comma between them.

4. Run the tests.

   ```sh
   python3.13 -m venv .venv && . .venv/bin/activate
   pip install -r requirements-dev.txt
   python -m pytest
   ```

5. Deploy, with the virtual environment still active. This first runs `build.sh`, which downloads the Linux packages into `inventory_api/build`. At the end the CLI prints the URL of the app.

   ```sh
   catalyst deploy --only appsail:inventory-api
   ```

To try the API without Catalyst, with data in memory:

```sh
API_KEYS=local-key-for-trying-things python test/run_local.py
```

## API

```sh
URL=http://127.0.0.1:9000   # or your AppSail URL
KEY=local-key-for-trying-things

curl "$URL/health"

curl -X POST "$URL/items" -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
  -d '{"sku":"AB-1","name":"M6 bolt","unit":"box","reorder_level":5}'

curl -X POST "$URL/items/AB-1/movements" -H "X-API-Key: $KEY" \
  -H "Content-Type: application/json" -H "Idempotency-Key: po-1001-line-1" \
  -d '{"direction":"in","quantity":20,"reason":"purchase","reference":"PO-1001"}'

curl "$URL/items/AB-1" -H "X-API-Key: $KEY"
```

| Route | What it does |
|---|---|
| `POST /items` | Create. `sku`, `name`, optional `unit` and `reorder_level` |
| `GET /items?limit=50&cursor=0` | List without stock. Pass `next_cursor` back as `cursor` |
| `GET /items/{sku}` | One item with `stock` and `needs_reorder` |
| `PATCH /items/{sku}` | Change `name`, `unit` or `reorder_level` |
| `POST /items/{sku}/movements` | `direction` (`in` or `out`), `quantity`, `reason`, optional `reference` |
| `GET /items/{sku}/movements?limit=50&before=8` | Newest first. Pass `next_before` back as `before` |

| Status | Meaning |
|---|---|
| 200 on a movement | This key was already used for the same movement. Nothing was added |
| 401 | Missing or wrong key |
| 409 | SKU exists, not enough stock, or the key was used for something else |
| 422 | The input is not valid |
| 503 | Storage failed, too many changes to one SKU at once, or `API_KEYS` is not set up. Repeat a movement with the same `Idempotency-Key` |

SKUs and idempotency keys ignore upper and lower case.

## Things that can catch you out

- The CLI zips the build folder as it is and does not run pip. A plain `pip install -t` on a Mac puts a Mac copy of `pydantic-core` in it, which Linux cannot load. `build.sh` asks for Linux files.
- `build.sh` installs only what `requirements.txt` lists. If you add a package, add what it needs too. CI checks this.
- The app must listen on the port in `X_ZOHO_CATALYST_LISTEN_PORT`, on `0.0.0.0`.
- AppSail forwarded `POST` requests in chunks, without a `Content-Length` header, on 25 December 2026. Do not require that header. This app counts the bytes as they arrive instead.
- In the Python SDK, the first argument of `initialize()` is an app name. Pass the request as `req=request`.
- SDK calls block. Keep the endpoints as plain `def`, not `async def`.
- The protection against lost changes depends on the unique columns holding when inserts arrive together. The docs say [Is Unique](https://docs.catalyst.zoho.com/en/cloud-scale/help/data-store/columns/) prevents duplicate values, and it held in the live tests in [RESULTS.md](RESULTS.md). That is an observation, not a guarantee.
- Many changes to the same SKU at the same moment make requests retry, and some get a 503: 6 of 20 in one live test. Send those again with the same `Idempotency-Key`.
- `GET /items` pages by ROWID, which is not always the order in which rows were added. An item that is added while you page can be missed.
- Two `PATCH` requests to the same item can overwrite each other. For the same field, the last one wins.
- Anyone with an API key can do everything. There are no roles.
- AppSail stops a request [after 30 seconds](https://docs.catalyst.zoho.com/en/faq/serverless/appsail-resource-limits/) by default, but the movement may have been saved. Repeat it with the same `Idempotency-Key`.

## When not to use this

- You need one change across several items to succeed or fail together, such as a transfer between warehouses. Each movement here is saved alone.
- One SKU changes many times per second. All its changes go through one sequence.
- You need lots, serial numbers, costs or several locations.

## Limits

Limits of Catalyst itself that this repo mentions are defaults or what one test project showed, not fixed ceilings. Catalyst support can raise soft limits on request: write to support@zohocatalyst.com with your project, the limit and the number you need. See [Catalyst limits and how to raise them](https://github.com/srinathpasupathi/catalyst-examples/blob/main/limits.md).

## Related examples

- [catalyst-csv-import-python](https://github.com/srinathpasupathi/catalyst-csv-import-python): import a large CSV file and resume if time runs out
- [catalyst-currency-rates](https://github.com/srinathpasupathi/catalyst-currency-rates): convert currencies with daily European Central Bank rates
- [catalyst-api-keys](https://github.com/srinathpasupathi/catalyst-api-keys): add API keys and rate limits to an API
- [catalyst-audit-log](https://github.com/srinathpasupathi/catalyst-audit-log): record who did what, and notice later changes

All examples, sorted by what you want to build: [catalyst-examples](https://github.com/srinathpasupathi/catalyst-examples).

## License

MIT
