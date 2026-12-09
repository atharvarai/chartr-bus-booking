# Architecture

```mermaid
flowchart LR
    client[Passenger client] -->|REST + token| api[Django / DRF API]
    api <--> db[(SQLite or PostgreSQL)]
    api -->|initiate + submit| provider[Chartr mock payment API]
    beat[Celery Beat] -->|every 10s| broker[[Broker: filesystem or Redis]]
    broker --> worker[Celery worker]
    worker <--> db
    worker -->|GET transaction status| provider
```

## Components

- **Django API** (`accounts`, `transit`, `bookings` apps). Handles auth, route and fare
  lookup, booking creation and starting a payment. The fare is always computed here from
  the imported data; the client never sends an amount.
- **Database.** Routes, stops and fares imported from the CSVs, plus users, bookings and
  payments. The `Payment` row is the source of truth for what still needs checking
  (`status = pending` and `next_check_at`).
- **Celery Beat.** One schedule entry, `poll_pending_payments`, every
  `PAYMENT_POLL_INTERVAL` seconds.
- **Celery worker.** Runs the sweep and the per-payment `check_payment_status` tasks.
- **Mock payment API.** Three calls: initiate payment, submit transaction, get
  transaction status.

## Payment flow

```mermaid
sequenceDiagram
    participant P as Passenger
    participant A as API
    participant D as DB
    participant M as Mock provider
    participant B as Beat + worker

    P->>A: POST /api/bookings/
    A->>D: validate journey, price it, save Booking (pending)
    A-->>P: 201 reference

    P->>A: POST /api/bookings/{ref}/pay/
    A->>D: get or create Payment (created)
    A->>M: POST /v1/payments (booking ref, route, stops, fare)
    M-->>A: payment_reference
    A->>M: POST /v1/payments/{ref}/transactions {upi}
    M-->>A: transaction_id, pending
    A->>D: Payment pending, next_check_at = now + 5s
    A-->>P: 202 pending

    loop every 10s
        B->>D: claim pending payments that are due
        B->>M: GET /v1/transactions/{id}
        alt succeeded
            B->>D: Payment succeeded, Booking confirmed
        else failed
            B->>D: Payment failed, Booking failed
        else pending or error
            B->>D: next_check_at = now + backoff
        end
    end

    P->>A: GET /api/bookings/{ref}/
    A-->>P: latest known status
```

## Why it holds together under retries

- Every provider call is idempotent on their side: the same booking ID returns the same
  payment reference, and the same reference returns the same transaction. The API stores
  the payment reference as soon as it has one, so a retried `pay` after a timeout resumes
  from where it stopped, and two concurrent `pay` calls converge on one transaction.
- Status updates only move a payment out of `pending` inside a row lock. A duplicate or
  late check sees a resolved payment and does nothing.
- The sweep pushes `next_check_at` forward before queueing a check, so a slow worker does
  not get the same payment queued on every tick. If the worker dies, the claim expires
  after 60s and the next sweep picks the payment up again.
- Polling state lives in the database, not in the broker. Losing the queue, or restarting
  the worker, costs at most one sweep interval.
