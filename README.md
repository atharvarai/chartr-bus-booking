# Chartr bus booking backend

Django + DRF backend for booking a bus journey and paying through Chartr's mock payment
provider. Passengers register, look up a route and fare, create a booking and pay for it.
A Celery Beat schedule polls pending transactions until the provider reports success or
failure, then confirms or fails the booking.

- `docs/REPORT.md`: what was built, decisions, assumptions, open items
- `docs/ARCHITECTURE.md`: how the API, database, scheduler and provider fit together

## Requirements

- Python 3.10+ (developed on 3.13)
- No other services are required. By default the app uses SQLite and Celery's filesystem
  broker. PostgreSQL and Redis can be switched in with environment variables (see below).

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env          # then set PAYMENT_API_KEY in .env
python manage.py migrate
python manage.py import_transit_data      # loads data/23112026_*.csv, ~2s
```

`import_transit_data` takes `--dir` and `--prefix` if you want to load a different export.
Re-running it upserts, so it is safe after bookings exist.

## Running

Three processes, each in its own terminal (with the venv active):

```bash
python manage.py runserver                 # API on http://127.0.0.1:8000
celery -A config worker -l info            # runs status checks
celery -A config beat -l info              # schedules the sweep every 10s
```

The worker uses a thread pool by default (`CELERY_WORKER_POOL`), since the work is HTTP
calls to the provider. Run exactly one beat process.

## Configuration

All settings are read from the environment, or from `.env` in the project root. The API
key is only ever read from there; `.env` is git-ignored.

| Variable | Default | Notes |
| --- | --- | --- |
| `PAYMENT_API_BASE_URL` | `http://65.1.55.43:8000` | Mock provider |
| `PAYMENT_API_KEY` | (empty) | Sent as `X-API-Key`. Required for payments |
| `PAYMENT_API_TIMEOUT` | `10` | Seconds per provider call |
| `PAYMENT_POLL_INTERVAL` | `10` | Seconds between Beat sweeps |
| `PAYMENT_POLL_MIN_DELAY` / `PAYMENT_POLL_MAX_DELAY` | `5` / `300` | Per-payment backoff between checks |
| `DATABASE_URL` | `sqlite:///db.sqlite3` | e.g. `postgres://user:pass@localhost:5432/chartr` |
| `CELERY_BROKER_URL` | `filesystem://` | e.g. `redis://localhost:6379/0` |
| `DJANGO_SECRET_KEY`, `DJANGO_DEBUG`, `DJANGO_ALLOWED_HOSTS` | dev values | Set these outside local dev |

## API

Authentication is DRF token auth: send `Authorization: Token <token>`. Route and fare
lookups are public; everything under `/api/bookings/` needs a token and only returns the
caller's own bookings. Money is always integer paise.

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/api/auth/register/` | Create account, returns token |
| POST | `/api/auth/login/` | Returns token |
| POST | `/api/auth/logout/` | Revokes token |
| GET | `/api/auth/me/` | Current user |
| GET | `/api/routes/?search=&stop=` | Find routes by code, or by a stop name/code they serve |
| GET | `/api/routes/{id}/` | Route with stops in travel order |
| GET | `/api/routes/{id}/fare/?boarding_sequence=&destination_sequence=&is_ac=` | Fare quote |
| POST | `/api/bookings/` | Create booking |
| GET | `/api/bookings/` | List own bookings, newest first |
| GET | `/api/bookings/{reference}/` | Booking with latest known payment status |
| POST | `/api/bookings/{reference}/pay/` | Initiate payment and submit the UPI transaction |

Stops are addressed by their `sequence` on the route rather than by stop code, because a
few routes list the same stop code twice (loops, or both sides of a road).

### Example session

```bash
API=http://127.0.0.1:8000/api

curl -s -X POST $API/auth/register/ -H 'Content-Type: application/json' \
  -d '{"username": "asha", "password": "bus-ride-2026"}'
# {"token": "9f1c...", "user": {"id": 1, "username": "asha", ...}}

TOKEN=9f1c...

curl -s "$API/routes/?search=0118"
# {"count": 1, "results": [{"id": 3333, "code": "0118EXT(NS)DOWN", "agency": "DTC", "num_stops": 39}]}

curl -s "$API/routes/3333/"
# {"id": 3333, "code": "0118EXT(NS)DOWN", ..., "stops": [{"sequence": 0, "code": "MORI_GATE_TERMINAL", ...}, ...]}

curl -s "$API/routes/3333/fare/?boarding_sequence=0&destination_sequence=20&is_ac=true"
# {"route_id": 3333, "route_code": "0118EXT(NS)DOWN", "is_ac": true,
#  "boarding_stop": {...}, "destination_stop": {...}, "amount_paise": 2000, "currency": "INR"}

curl -s -X POST $API/bookings/ -H "Authorization: Token $TOKEN" -H 'Content-Type: application/json' \
  -d '{"route_id": 3333, "boarding_sequence": 0, "destination_sequence": 20, "is_ac": true}'
# 201 {"reference": "BK-A4L62SC6UE", "status": "pending", "fare_paise": 2000, "payment": null, ...}

curl -s -X POST $API/bookings/BK-A4L62SC6UE/pay/ -H "Authorization: Token $TOKEN" \
  -H 'Content-Type: application/json' -d '{"payment_method": "upi"}'
# 202 {"reference": "BK-A4L62SC6UE", "status": "pending",
#      "payment": {"status": "pending", "provider_reference": "pay_...", "transaction_id": "txn_...", ...}}

# ~20-40s later, after the scheduler has checked the transaction:
curl -s $API/bookings/BK-A4L62SC6UE/ -H "Authorization: Token $TOKEN"
# {"reference": "BK-A4L62SC6UE", "status": "confirmed", "confirmed_at": "...",
#  "payment": {"status": "succeeded", "resolved_at": "...", ...}}
```

Booking status is `pending` until the provider resolves the transaction, then
`confirmed` (payment succeeded) or `failed` (payment failed).

Errors: `400` for invalid input or journeys, `401` without a token, `404` for a booking
that is not yours, `409` when paying a booking that is already confirmed or failed, `502`
when the provider cannot be reached (the booking stays pending and `pay` can be retried).

## Tests

```bash
python manage.py test
```

26 tests covering auth, journey validation and fare lookup, the CSV import, booking
ownership, the payment start flow (including retries after a provider timeout), status
polling and backoff, the Beat sweep, and the HTTP client's error mapping. Tests use a fake
provider and never call the real API.
