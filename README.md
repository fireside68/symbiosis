# Symbiosis

**Real-time, multi-tenant security event triage.** Devices (IDS sensors, firewalls, badge readers, cameras, robots) fire raw alerts at Symbiosis; it normalizes them into events, pushes them live to every analyst watching that tenant, and lets exactly one analyst claim each event, with an audit trail the database itself refuses to rewrite.

![Symbiosis dashboard: a live feed of security events with severity badges, one claimed and in progress](docs/dashboard.png)

## What it does

1. **Ingest.** A device `POST`s a raw alert to `/ingest/`. The payload is stored untouched as evidence (`RawAlert`) and the request returns `202 Accepted` immediately.
2. **Normalize.** After the transaction commits, a Celery task turns the raw alert into an `Event`: parses the timestamp, picks a summary, finds or registers the device, scores severity, and snapshots the device's location at that moment.
3. **Broadcast.** The new event is published to the tenant's channel group. Every analyst subscribed to that tenant over GraphQL subscriptions sees it appear without refreshing.
4. **Triage.** Analysts claim an event (open → in progress) and resolve it with a note (in progress → resolved). Each transition is written to an append-only `AnalystAction` log in the same transaction.

## Design decisions worth a look

- **Claims are a single conditional `UPDATE`.** `claimEvent` runs `UPDATE … WHERE id = ? AND status = 'open' AND tenant_id IN (your tenants)`. If two analysts click Claim at the same instant, the database picks exactly one winner; there's no read-then-write race to lose. See `api/schema.py`.
- **"Not yours" looks the same as "doesn't exist."** Tenant scoping is folded into that same `WHERE`, so a failed claim never reveals whether an event ID exists in someone else's tenant.
- **The audit log is append-only at the database level.** A Postgres trigger (`events/migrations/0003_append_only_trigger.py`) raises on any `UPDATE` or `DELETE` of `AnalystAction`. The app can't tamper with history even if it wanted to.
- **Evidence and interpretation are separate tables.** `RawAlert` keeps the payload exactly as received; `Event` is Symbiosis's reading of it. Re-scoring or fixing a parser never destroys the original.
- **Two clocks per event.** `occurred_at` is what the device claims (and an attacker could influence); `received_at` is what the server knows.
- **Locations are snapshotted.** Robots move. An event records where the device was when it fired, not where it is now.
- **Side effects wait for commit.** Task dispatch and live broadcasts use `transaction.on_commit`, so nobody is ever notified about a row that later rolled back.
- **Cursor pagination on the feed.** Offsets skip or repeat rows on a live, growing list; the `events` query pages by last-seen ID instead.
- **The dashboard is a plain client of the public API.** `/dashboard/` is a static page that talks to the same GraphQL endpoint (HTTP for queries and mutations, `graphql-ws` for subscriptions) that any other client would.

## Stack

| Layer | Choice |
| --- | --- |
| Web framework | Django 5.2 (ASGI via Daphne) |
| API | GraphQL with [Strawberry](https://strawberry.rocks/): queries, mutations, subscriptions |
| Realtime | Django Channels; Redis channel layer in production, in-memory locally |
| Background work | Celery; Redis broker in production, eager (inline) locally |
| Database | PostgreSQL 16 in production, SQLite for zero-setup local dev |
| Admin | Django admin with [Unfold](https://unfoldadmin.com/) for tenants and memberships |
| Auth | Django sessions, shared by HTTP and WebSocket connections |

## Run it locally

Needs Python 3.12+.

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python manage.py migrate
python manage.py seed_demo     # two tenants, three users, five sample alerts
python manage.py runserver
```

Open <http://localhost:8000/dashboard/> and log in as `analyst` / `analystpw1`.

With no `REDIS_URL` set, everything runs in one process: Celery tasks execute inline and the channel layer is in memory. That's enough to see the whole flow.

### Demo accounts (from `seed_demo`)

| User | Password | Can see |
| --- | --- | --- |
| `analyst` | `analystpw1` | Acme Robotics only |
| `outsider` | `outsiderpw1` | Nothing (every query is rejected) |
| `admin` | `adminpw123` | Django admin at `/admin/` |

### Watch an alert arrive live

With the dashboard open, fire an alert from another terminal:

```bash
curl -X POST localhost:8000/ingest/ \
  -H 'content-type: application/json' \
  -d '{"tenant_id": 1, "source_id": "reader-22", "source_type": "card_reader",
       "payload": {"message": "Tailgating detected at loading dock door", "severity": "high"}}'
```

It shows up at the top of the feed without a refresh.

### With Postgres and Redis

`docker-compose.yaml` starts Postgres (on port 5433) and Redis. Point the app at them and run a Celery worker alongside the web server:

```bash
docker compose up -d
export DATABASE_URL=postgres://symbiosis:symbiosis@localhost:5433/symbiosis
export REDIS_URL=redis://localhost:6379/0
python manage.py migrate        # also installs the append-only audit trigger
python manage.py seed_demo
python manage.py runserver      # terminal 1
celery -A config worker -l info # terminal 2
```

## API at a glance

The GraphQL endpoint is `/graphql/` (Strawberry's GraphiQL explorer is served there in a browser).

```graphql
mutation { login(username: "analyst", password: "analystpw1") { ok message } }

query { myTenants { id name } }

query { events(tenantId: 1, status: "open", first: 20) { id severity summary occurredAt } }

mutation { claimEvent(id: 3) { ok message event { id status } } }

mutation { resolveEvent(id: 3, note: "False positive, maintenance window") { ok message } }

subscription { eventUpdates(tenantId: 1) { intent event { id status summary } } }
```

Ingest is a plain JSON endpoint:

```
POST /ingest/
{ "tenant_id": 1, "source_id": "ids-01", "source_type": "ids",
  "payload": { "message": "...", "severity": "high", "timestamp": "2026-12-21T18:00:00Z" } }
```

## Project layout

```
config/    settings, ASGI routing (HTTP + WebSocket), Celery app
ingest/    RawAlert model, /ingest/ endpoint, normalization task
events/    Tenant, Membership, Device, Event, AnalystAction; dashboard; seed_demo
api/       GraphQL schema: queries, mutations, subscriptions
```

## Origin

Symbiosis started as a take-home interview project and has since been built out into a working tool.
