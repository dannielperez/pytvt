# Runtime plate-stream ownership contract

Scope: acknowledged plate streams served by **pytvt-runtime** (`plateStream*` operations), consumed
through pytvt's `SyncRuntimeClient.subscribe_plate_events` / `RuntimePlateEventStream` by the
**UniqueOS** LPR listener (`uniqueos:lpr:<device pk>` stream ids). Runtime-side design:
pytvt-runtime `docs/design/plate-subscription-liveness.md` §9–11.

## 1. Who owns what

| Thing | Owner | Lifetime |
|---|---|---|
| stream id (`uniqueos:lpr:<pk>`) | the consumer (UniqueOS) | stable across consumer restarts |
| recorder subscription, callback queue, retained (unacked) delivery | one pytvt-runtime plate worker per recorder identity (host, port, user) | until stop, liveness recycle, orphan lease, worker failure or runtime restart |
| `consumer_generation` (ownership token) | pytvt-runtime liveness tracker, per stream id | minted on every start/attach; monotonic within one runtime process |
| `RuntimePlateEventStream` handle | one consumer thread | until `detach()`, `stop()`, `close()`, or a stale-consumer rejection |

The subscription is the runtime's, **not** the handle's. A handle is a lease on it.

## 2. Ending a handle: detach vs stop

| Call | Wire | Subscription | Buffered / unacked events |
|---|---|---|---|
| `detach()` | nothing (local only) | keeps running | kept; replayed (unacked first) to the next start with the same stream id |
| `stop(timeout_ms=None)` | `plateStreamStop` | destroyed (unsubscribe + logout) | discarded |
| `close(discard_unacked=False, timeout_ms=None)` / `with` exit | stop **or** nothing | historical rule, unchanged | see below |

`close()` is unchanged: on an acknowledged stream with a delivery that is pending (polled, not
acked) or uncertain (a poll was sent but did not return a valid response) it **detaches**;
otherwise, or with `discard_unacked=True`, it **stops**. A successful empty poll clears the
uncertainty, so a clean consumer shutdown between polls takes the stop branch.

Detach does not need to destroy anything, and must not: a detaching consumer is usually about
to be replaced (restart, deploy) and the retained delivery is the evidence it has not persisted.

`stop()` is idempotent once it succeeded. Any failure other than a stale-consumer rejection leaves
the handle open, because the stop is unproven; the caller may retry it or `detach()`.

## 3. Generations and stale consumers

* Every `plateStreamStart` (new subscription or re-attach) increments `consumer_generation` and
  reports it in `result.liveness.consumer_generation` (liveness `observe`/`recover` only).
* `subscribe_plate_events(..., consumer_fencing=True)` adopts that value and sends it as
  `consumerGeneration` on every poll, ack and stop of that handle. Start never carries it: the
  runtime mints it there. A caller cannot choose its own token; the runtime would reject any value
  that is not its current generation.
* A request carrying an older generation is rejected **without touching the subscription**:
  - pytvt-runtime with the companion change: wire kind `stale_consumer` on poll, ack and stop;
  - pytvt-runtime `37d6266` (ownership PR #76): `operation_error` with message
    `plate stream belongs to a newer consumer`, poll and ack only (a stale **stop** is not fenced
    there and still destroys the successor's subscription).
  pytvt maps both (the second only for a fenced handle) to `RuntimeStaleConsumerError`
  (`kind == RuntimeErrorKind.STALE_CONSUMER`), marks the handle `superseded` and closed, and never
  retries. `close()` on a superseded handle sends nothing.
* Unfenced (default), or against a runtime with liveness `off`/older than liveness: no token is
  sent, the wire is byte-for-byte what it was, and the last consumer to act wins. In that mode a
  superseded consumer's `ack()` can acknowledge its successor's delivery and its `close()` can stop
  the successor's subscription (observed end to end against the fixture worker).
* Consumer policy (UniqueOS, later step): on `RuntimeStaleConsumerError` do **not** immediately
  re-subscribe; another live consumer owns the source. Re-subscribing would supersede it in turn
  and two consumers would ping-pong.

## 4. Liveness on the handle

`RuntimePlateEventStream.liveness` is the runtime's last report (start, poll, ack):
`state` is one of `fresh`, `active`, `quiet`, `suspect`, `recovering`, `degraded`, or `unknown`.
`unknown` means the runtime sent no report (liveness off, older runtime), has no record, or sent a
state this pytvt does not know (`reported_state` keeps the raw string). Parsing is lenient and never
raises; a malformed field is `None`. Recover-mode fields (`recovery_budget_remaining`,
`degraded_reason`, `deferred_reason`, ...) are `None` in observe mode. `recovering` means the
runtime recycled the subscription and the next poll fails `plate stream is not active`: the
consumer re-subscribes. `degraded` means evidence persists after the recovery budget; the runtime
keeps slow retries and the consumer should raise an operator-visible coverage condition.

## 5. Expiry

* A detached subscription nobody re-attaches to runs until: an explicit stop by its owner, a
  runtime restart, a liveness recycle (recover mode, positive evidence only), or the orphan lease
  `TVT_RUNTIME_PLATE_ORPHAN_SECONDS` (recover mode, off by default, 300 s–24 h), which stops it with
  a counted discard (`orphan_discarded_events_total`).
* With the lease off (default) an abandoned subscription never expires; it holds a recorder login.
  The recorder-side subscription lease (`subscription_lease_seconds`) is report-only.

## 6. Timeouts

Every exchange runs under one monotonic deadline covering connect, send and receive.

| Operation | Bound |
|---|---|
| start, ack, stop (default) | client `timeout_ms` (UniqueOS: `TVT_RUNTIME_CLIENT_TIMEOUT`, 30 s) |
| poll | `waitMilliseconds` (≤ 10 s) + 1 s operation + 6 s response grace |
| `ack(timeout_ms=)`, `stop(timeout_ms=)`, `close(timeout_ms=)` | absolute `timeout_ms` (1000–60000) for the whole exchange |
| `detach()` | no I/O |

A consumer with a shutdown grace window should pass `close(timeout_ms=...)` below it. UniqueOS's
broker gives the fleet child 15 s (`ACCESS_CONTROL_LPR_BROKER_SHUTDOWN_GRACE_SECONDS`) before
SIGKILL, while the default stop deadline is 30 s.

## 7. Rollout (version-compatible)

1. **pytvt-runtime** with the stale-consumer kind and fenced stop. Flags stay `off`: nothing
   changes on the wire for any current client (`tests/test_plate_off_mode_golden.py`).
2. **pytvt** with this client (fencing opt-in, default off). Pin it into pytvt-runtime (tests use
   the client) and UniqueOS. With fencing off and any runtime, the wire is unchanged.
3. **UniqueOS** pin bump, then consume: `consumer_fencing=True`, `close(timeout_ms=<below grace>)`,
   explicit `detach()` on restart paths and `stop()` only when a source is removed/disabled,
   `liveness` into source health, `RuntimeStaleConsumerError` as a non-retrying terminal outcome.
4. Turn runtime liveness to `observe` on UAT; fencing engages only now (generations are reported).
   Then `recover`, and optionally the orphan lease, per the runtime design doc.

Any order of 1–3 is safe; fencing a stop requires step 1 to be live before step 4.

## 8. Contract tests

* pytvt-runtime `tests/test_plate_client_contract.py` drives the real socket server and plate
  worker (fake recorder) and records `tests/fixtures/plate_client_contract.json`.
* pytvt `tests/test_runtime_plate_lifecycle.py` replays the same file
  (`tests/fixtures/runtime_plate_contract.json`) through `_parse_response`. After an intentional
  wire change, regenerate it in pytvt-runtime and copy it here.
