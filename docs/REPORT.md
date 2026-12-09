# Project report

## What was built

A Django 5.2 / DRF backend with three apps:

- `accounts`: registration, login and logout with DRF tokens.
- `transit`: `Route`, `Stop` and `Fare` models, an idempotent CSV import command, and
  public endpoints to search routes, list stops in travel order and quote a fare.
- `bookings`: `Booking` and `Payment` models, the payment provider client
  (`gateway.py`), the booking and payment logic (`services.py`) and the Celery tasks
  that poll pending transactions (`tasks.py`).

The whole flow was run against the live mock provider: register, quote, book, pay, and
let Beat and the worker resolve the transactions. Of the four test bookings, two were
confirmed and two failed, which matched what the provider returned for each transaction.
Polling stopped once each one resolved. A separate run with the worker stopped during
payment showed it catching up on restart.

## Key decisions

**Fares come from the database, not the client.** The booking request carries only the
route, the two stop positions and the AC flag. The fare is looked up and stored on the
booking, and the payment uses that stored amount. Later re-imports don't change existing
bookings.

**Stops are identified by sequence.** Ten routes list the same stop code twice: usually
two consecutive stops with the same name, sometimes a real loop (e.g. route 3773 passes
`TELEPHONE_EXCHANGE` at positions 21 and 40). A stop code alone can't tell those apart,
so the API uses the position on the route. The stop codes are still what gets sent to
the provider.

**Only forward journeys are valid.** The pair file has every pair in both directions with
the same fare. Routes are directional (`...UP` / `...DOWN` are separate routes), so the
import keeps only pairs where the destination comes after the boarding stop, and the
database enforces it with a check constraint.

**Payment start is synchronous, status tracking is asynchronous.** `POST .../pay/` calls
initiate and submit inline so the passenger gets immediate feedback (a `502` if the
provider is down). Everything after that is the scheduler's job.

**Leaning on provider idempotency instead of holding locks over HTTP.** The provider
dedupes on booking ID and payment reference, so `pay` stores the reference as soon as it
has one and simply re-calls on retry. No database transaction stays open during a network
call.

**Database-driven polling with backoff.** Beat runs one cheap sweep every 10s. It selects
pending payments whose `next_check_at` is due, claims them, and queues one check task
each. Each check backs off (5s, 10s, 20s ... capped at 5 min), so a payment that stays
pending for a long time doesn't get checked every 10 seconds. Resolved payments are never
selected again, which is how "stop checking" is enforced.

**State transitions are guarded.** Payment `pending -> succeeded/failed` and the matching
booking update happen in one transaction under `select_for_update`, and only from
`pending`. Repeated or out-of-order checks are no-ops.

**Zero-dependency local run.** This machine had no Postgres, Redis or Docker, so the
defaults are SQLite and Celery's filesystem broker. Both are swapped through
`DATABASE_URL` and `CELERY_BROKER_URL` without code changes. The worker defaults to a
thread pool: the tasks are I/O-bound, and the prefork pool fails on macOS with Python 3.13
(billiard falls back to spawn).

## Assumptions

- Fare = `bf + tl` from `fare_details`, in rupees, converted to paise. `tl` is 0 in the
  supplied data.
- AC and non-AC are two fare tables for the same route. The passenger picks one with
  `is_ac` (default `false`).
- The route code sent to the provider is the route `name` from the CSV (e.g.
  `0118EXT(NS)DOWN`).
- UPI is the only payment method; the provider rejects anything else.
- A failed payment is final for that booking. The provider ties one payment to one
  booking ID and returns the same failed transaction on retry, so the passenger books
  again to retry.
- One passenger, one journey, one payment per booking, as the brief says.
- Route and fare lookups are public; only bookings need a login.

## Incomplete work / what I'd do next

- **Stuck payments.** A payment that never leaves `pending` is checked forever (at the
  5-minute cap). Production would want an expiry that marks it for review, and an alert.
- **Half-started payments.** If `pay` fails after initiate but before submit, the payment
  stays `created` until the passenger retries. The scheduler could finish these itself.
- **Postgres and Redis not exercised.** Both are wired up and the config is checked, but
  all runs used SQLite and the filesystem broker. Row locking (`select_for_update`,
  `skip_locked`) only takes effect on Postgres.
- **No Docker setup**, for the same reason: no Docker available to verify one.
- **Auth is basic.** Tokens don't expire and there is no rate limiting on login.
- **No API schema/Swagger** for this service; the README lists the endpoints.
- **Provider webhooks.** The mock only supports polling. With a real provider, a webhook
  would be the primary signal and polling the fallback.
