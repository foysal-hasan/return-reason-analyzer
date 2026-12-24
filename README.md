# Return reason analyzer

See why products come back, what each cause costs and what to fix first.

![Report of an invented shop: the loss for each cause, the products that stand out, and the notes behind one cause](docs/images/main.png)

## What it does

A shop knows how many products come back, but rarely why, or what each reason costs. This tool reads an export of
returns and answers both. It is for owners and operations staff of online shops.

- Upload a CSV with a return number, a SKU and the customer's note. Add costs to see money, and units sold to see rates.
- See the loss for each cause, the average per return, and the share of the total.
- See products where one cause is clearly more common than for your other products.
- Read the notes behind each cause, grouped by similar wording, and correct a cause. The report follows.
- Search the notes by words and by meaning.
- See usual first steps for each cause, and what preventing a part of the returns would have saved.
- Let the AI label unclear notes and write a short brief, if you want.

## How it works

```
returns.csv ─► checks ─► cause from word patterns ─► report: loss, products, similar notes
sales.csv  ─┘                  ▲       ▲
                 corrections by you   labels by AI, for notes the patterns do not know
```

**Loss** is shipping plus handling, plus the unit cost when the item cannot be sold again. The refund is not counted: it
is revenue you give back, and the page shows it separately. When a cost is missing, the page says that the true loss is
higher.

**Products that stand out** pass Fisher's exact test against all other products. The test gets stricter with every
product and cause that is compared, so that a report without any real difference shows a product in at most about 1 of
20 cases. At least 3 returns are needed.

## Where AI is used, and how it is checked

- **Labels for unclear notes.** Up to 60 notes per click. The model must choose a known cause and copy words from the note.
  Code rejects an unknown cause and a quote that is not in the note, and lists what it rejected. A cause that a person
  set is never replaced.
- **The brief.** The model gets the main figures, not the notes. Code removes every sentence with a number that is not in
  those figures. It cannot check numbers written as words, or whether the advice is good. The page says so.
- **Search by meaning** uses a small embedding model that runs on your own server.

The first causes, all amounts and the products that stand out are calculated without AI. Without a key everything else
works, and the page says why there is no label or brief. The checks are tested with prepared answers. Output of the live
model has not been tried.

## How good it is

`uv run pytest -q -s tests/unit/test_return_reason_analyzer.py -k labelled` sorts 72 short English notes with a known cause
(`tests/return_notes.tsv`):

| Result | Notes |
|---|---|
| Right cause, or rightly left open | 62 |
| Wrong cause | 1 |
| Left “not classified” although the cause is clear | 9 |

The notes are synthetic. They were written for this test by somebody who had seen the patterns, and the patterns for late
deliveries were improved with them. Expect a lower share on your own notes. The test does not cover long notes, other
languages or spelling mistakes.

## Try it with the API

Create a key on the account page. The outputs are shortened.

```sh
cat > returns.csv <<'CSV'
return_id,sku,product,unit_cost,shipping_cost,handling_cost,resaleable,reason
R1,MUG,Mug,10,5,2,no,Arrived in pieces
R2,MUG,Mug,10,5,2,yes,Changed my mind
R3,LMP,Lamp,20,6,2,yes,It wobbles on the table
CSV
curl $URL/api/v1/return-reason-analyzer/datasets -H "Authorization: Bearer $KEY" -F name=November -F returns=@returns.csv
# {"id":"01a2a696-ccf8-7e08-be71-5fc642bf9425","name":"November","status":"working","return_count":3, ...}

curl $URL/api/v1/return-reason-analyzer/datasets/$ID -H "Authorization: Bearer $KEY"
# {"status":"ready","report":{"returns":3,"loss":"32.00","incomplete_costs":0,"unclassified":1,"causes":[
#   {"id":"damaged","label":"Damaged in transit","count":1,"cost":"17.00","share":0.5312,"owner":"Warehouse", ...}, ...]}}

curl "$URL/api/v1/return-reason-analyzer/datasets/$ID/returns?cause=unclassified" -H "Authorization: Bearer $KEY"
# [{"return_id":"R3","product":"Lamp","reason":"It wobbles on the table","cause":"unclassified","source":"rules","loss":"8.00"}]
```

## Limits

- **The patterns read English.** Notes in other languages stay “not classified” until you or the AI label them. Grouping
  of similar notes and search by words know only Latin letters without accents.
- “Does not fit” and “wrong size” alone stay unclassified, because they do not say in which direction.
- A note with two causes counts for one of them. The API lists the other under `also`.
- Files: CSV in UTF-8 with commas, up to 10,000 returns and 5 MB. Excel files must be saved as CSV first. Numbers need a
  point for decimals.
- One currency per file. The amounts are shown without a currency.
- The number of returns your plan can store is limited, over all reports together.
- Dates count for the period only when they look like 2026-05-31.
- The usual first steps are common practice, not measured results. The “what if” figure is arithmetic, not a forecast.
- Similar notes are formed from the first 1,000 notes of a cause.
- The strict test can miss a real difference for products with few returns. Read their notes as well.

## Data and privacy

Stored: every row of the file, its embedding, the causes and who set them, the report, the brief, and the last 20
searches of each report. Everyone in your organization can see it. It stays until somebody deletes the report.

Customers sometimes write names or phone numbers in notes. They are stored and sent as they are, so remove them from the
export if you do not need them. The file needs no customer names.

Sent to Anthropic, only after a click: up to 60 unclear notes (1,000 characters each) with their return numbers, or the
main figures with product names for the brief.

Deleting a report removes its returns, labels and searches at once. Daily backups keep them for up to 14 more days.


## Run it on your computer

Needs [uv](https://docs.astral.sh/uv/) and Docker or Podman.

```sh
uv sync
deploy/dev.sh up                                                        # database, Redis, migrations
uv run uvicorn --factory entrypoints.api:create --port 8000 --reload    # http://127.0.0.1:8000
uv run platform-worker                                                  # in a second terminal
```

Sign up on the page. Without a mail server, the link to confirm your address is printed in the worker's log.
Everything except the AI features works without a key. To switch them on, set `ANTHROPIC_API_KEY` for the worker.

## Put it online

```sh
deploy/setup.sh                 # asks for domain, email and AI settings; creates passwords
deploy/deploy.sh --monitoring   # builds, backs up, migrates and starts everything with HTTPS
```

One server with 2 CPUs and 4 GB memory is enough to start. [docs/OPERATIONS.md](docs/OPERATIONS.md) covers the first
deployment, updates and undoing them, backups and restore, and what to do when something is wrong.

## What it comes with

| Part | What it does |
|---|---|
| Accounts | Sign-up, email confirmation, password reset, teams with roles, API keys, history |
| Separate customers | Every query names the customer, and Postgres row-level security enforces it again |
| AI spending limits | Per customer and for the whole service, reserved before each call |
| Background jobs | A queue in Postgres, saved together with the change that needs it |
| Monitoring | Grafana dashboard, Prometheus, and warnings by email: errors, speed, jobs, AI cost, database, disk, backups |
| Backups | Every day, checked when they are made, with a tested restore script |
| Build | GitHub checks lint, types and all tests against real Postgres and Redis, then publishes the image |

## Code

```
src/
  products/return_reason_analyzer/
    domain/             rules and calculations, without any framework
    application/        use cases, and the interfaces they need
    infrastructure/     Postgres and other outside systems
    api/  web/          HTTP routes, pages
  foundation/           accounts, limits, jobs, AI access, in the same layers
  entrypoints/          API server, worker, operator's commands
migrations/  deploy/  tests/  docs/
```

- [API](docs/API.md): every route. A running service describes each field at `/docs`.
- [Architecture](docs/ARCHITECTURE.md): how the parts work together, and why.

```sh
uv run ruff check . && uv run mypy && uv run pytest -q -n 4    # needs deploy/dev.sh up
```

## Not included

- Payments. Plans exist and are enforced; an operator sets them with `platform-admin set-plan`.
- Terms of service and a privacy policy. You need both before you take customers. Customers' texts are sent to
  Anthropic for the AI features, so name it as a processor of their data.
- Two-factor sign-in, single sign-on, and running on more than one server without changes to `compose.yaml`.

This repository is generated from a larger one that shares the foundation between products.
