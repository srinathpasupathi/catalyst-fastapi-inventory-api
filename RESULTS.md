# Test results

What happened when this app ran on a live Catalyst project.
I work on Catalyst at Zoho. The tests were run with Claude Code. The part that failed at first is included.

## Setup

| | |
|---|---|
| Test date | 25 December 2026 |
| Catalyst environment | Development |
| Data centre | India (`.in`) |
| AppSail | Stack `python_3_13`, 512 MB. It ran Python 3.13.17 on Linux x86_64, glibc 2.39 |
| Data | Made-up items |

These are observations from one morning, not guarantees. Other tests used the same project at the same time, so treat the timings as rough.

## Deploy

```sh
catalyst deploy --only appsail:inventory-api
```

```
> sh build.sh
DEPLOYMENT SUCCESSFUL: inventory-api
```

The packages that `build.sh` downloads on a Mac started on AppSail, including the compiled `pydantic-core`. The build folder was 14 MB.

## What failed first

Every `POST` got a 411. AppSail had forwarded the request with `Transfer-Encoding: chunked` and no `Content-Length`, and the app insisted on that header to limit the body size. The app now counts the bytes while they arrive. All results below are from after that change.

## Main path

```sh
curl -X POST "$URL/items" -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
  -d '{"sku":"ab-1","name":"M6 bolt","unit":"box","reorder_level":5}'
```

```json
{"sku":"AB-1","name":"M6 bolt","unit":"box","reorder_level":5,"stock":0,"needs_reorder":true}
```

| Request | Answer |
|---|---|
| `GET /health` | 200 |
| `GET /items` without a key or with a wrong one | 401 |
| `/docs`, `/redoc`, `/openapi.json` | 404 |
| Create an item, then the same SKU again | 201, then 409 |
| Movement of +20 | 201, `"stock_after":20` |
| The same movement with the same `Idempotency-Key` | 200, same movement, nothing added |
| Another quantity with that key | 409 |
| Take out more than there is | 409, `"stock":20` |
| Movement without a key header, or with quantity 0 | 422 |
| Movement for an unknown SKU | 404 |
| `GET /items/A'B` and `cursor=0 OR 1=1` | 422 |
| `PATCH` of the reorder level | 200, and the next read showed it |
| Body of 20,000 bytes | 413 |
| Broken JSON | 422 |

## Changes at the same time

After each test all movement rows of the SKU were read back. The numbers had to run from 1 without a gap, and every balance had to follow from the row before.

Over HTTP:

| Test | Result | Ledger |
|---|---|---|
| 40 movements of +1, 10 at a time, 503 repeated by the client | 40 added, after 8 answers with 503 | 40 rows, stock 40 |
| 20 movements of +1 at once, no repeat | 14 added, 6 got 503 | 14 rows, stock 14 |
| The same request 10 times at once, 3 rounds | Each round: one 201, nine 200 | 1 row each |
| Stock 5, 20 withdrawals of 1, 10 at a time | 5 added, 15 got 409 | Stock 0 |
| The same new SKU 8 times at once | One 201, seven 409 | |

Inside one AppSail process, with 25 threads that a barrier released together, 3 rounds:

| Test | Result in each round |
|---|---|
| Insert 25 rows with the same `seq_key` | 1 added, 24 refused |
| Stock 10, 25 withdrawals of 1 | 10 added, the rest refused, stock 0 |
| 25 copies of one movement | 1 added, 24 recognised as repeats |

In one of the rounds a withdrawal gave up with "too busy" and not "not enough stock". No movement was lost or added twice. A run of the same test before that took too long and AppSail stopped it with a 408.

The Python SDK (1.6.0) reports a duplicate like this, for `seq_key` and for `request_id`:

```
CatalystAPIError  code=DUPLICATE_VALUE  status_code=409
Duplicate value for seq_key. Please give a different value
```

## Timing

| Request | Time |
|---|---|
| First `/health` after a deploy, twice | 1.97 s and 1.93 s |
| First `/health` after about 8 idle minutes, once | 1.98 s |
| The next `/health` | 0.05 s |
| Read one item | About 0.1 s |
| Add a movement, nothing else going on | About 0.2 s |
| 20 movements of one SKU at once | 2.5 s in the middle, 4.6 s at most |

Measured from one computer, with the network included.

## Not tested

- Production environment and other data centres
- Several AppSail instances at once, on purpose
- A lost connection between the app and Data Store. Local tests cover it with a fake
- More than a few dozen movements for one SKU
