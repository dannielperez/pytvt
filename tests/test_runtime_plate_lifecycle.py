"""Plate-stream client lifecycle against recorded pytvt-runtime wire responses.

``tests/fixtures/runtime_plate_contract.json`` is recorded by pytvt-runtime's
``tests/test_plate_client_contract.py`` through its real socket server and
plate worker (fake recorder). Replaying it here keeps the client honest about
the field names the runtime actually sends. See
``docs/runtime_plate_stream_ownership.md`` for the contract these tests pin.
"""

from __future__ import annotations

import copy
import json
import queue
import socket
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from pytvt.runtime_client import (
    RuntimeClientError,
    RuntimeErrorKind,
    RuntimePlateEventStream,
    RuntimePlateLiveness,
    RuntimePlateStreamState,
    RuntimeRemoteError,
    RuntimeStaleConsumerError,
    SyncRuntimeClient,
    _exchange_timeout_seconds,
    _operation_timeout_ms,
    _parse_response,
)

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "runtime_plate_contract.json").read_text())
STREAM_ID = "uniqueos:lpr:1"


def _envelope(name: str) -> dict[str, Any]:
    return copy.deepcopy(FIXTURE[name])


def _with_liveness(name: str, liveness: Any) -> dict[str, Any]:
    envelope = _envelope(name)
    envelope["result"]["liveness"] = liveness
    return envelope


class ReplayClient(SyncRuntimeClient):
    """Answers each exchange with the next recorded envelope, parsed for real."""

    def __init__(self, *envelopes: dict[str, Any]) -> None:
        super().__init__(timeout_ms=30_000)
        self.envelopes = list(envelopes)
        self.jobs: list[dict[str, Any]] = []
        self.options: list[dict[str, Any]] = []
        self.deadlines: list[float] = []

    def _request(self, method, *, job=None, timeout_ms=None, total_timeout_ms=None, **_kwargs):
        assert method == "execute"
        self.jobs.append(copy.deepcopy(job))
        self.options.append({"timeout_ms": timeout_ms, "total_timeout_ms": total_timeout_ms})
        operation_ms = _operation_timeout_ms(timeout_ms, total_timeout_ms)
        self.deadlines.append(
            _exchange_timeout_seconds(operation_ms, self.timeout_seconds, total_timeout_ms=total_timeout_ms)
        )
        envelope = self.envelopes.pop(0)
        envelope["id"] = "request-1"
        return _parse_response(json.dumps(envelope).encode(), "request-1")

    @property
    def operations(self) -> list[str]:
        return [job["operation"] for job in self.jobs]


def _subscribe(client: SyncRuntimeClient, **options: Any) -> RuntimePlateEventStream:
    return client.subscribe_plate_events(
        "192.0.2.10",
        "admin",
        "secret",
        port=6036,
        channels=(1,),
        max_events=8,
        max_payload_bytes=1024,
        max_image_bytes=1024,
        max_buffer_bytes=4096,
        stream_id=STREAM_ID,
        acknowledged_delivery=True,
        **options,
    )


# ── liveness ────────────────────────────────────────────────────────────────


def test_recorded_liveness_is_exposed_from_start_poll_and_ack() -> None:
    client = ReplayClient(_envelope("start"), _envelope("poll_event"), _envelope("ack"))
    stream = _subscribe(client)

    started = stream.liveness
    assert isinstance(started, RuntimePlateLiveness)
    assert started.reported is True
    assert started.state is RuntimePlateStreamState(FIXTURE["start"]["result"]["liveness"]["state"])
    assert started.consumer_generation == FIXTURE["start"]["result"]["liveness"]["consumer_generation"]
    assert started.subscription_generation == 1
    assert started.inherited is False

    stream.get(timeout=0)
    assert stream.liveness.state is RuntimePlateStreamState(FIXTURE["poll_event"]["result"]["liveness"]["state"])
    stream.ack()
    assert stream.liveness.state is RuntimePlateStreamState(FIXTURE["ack"]["result"]["liveness"]["state"])
    assert stream.liveness.inherited is True


@pytest.mark.parametrize("name", ["suspect", "recovering", "degraded", "unknown"])
def test_recorded_recovering_degraded_and_unknown_reports_parse(name: str) -> None:
    report = FIXTURE["liveness_states"][name]
    client = ReplayClient(_envelope("start"), _with_liveness("poll_legacy_no_token", report))
    stream = _subscribe(client)

    with pytest.raises(queue.Empty):  # the recorded poll carried no event
        stream.get(timeout=0)

    liveness = stream.liveness
    assert liveness.state is RuntimePlateStreamState(name)
    assert liveness.degraded is (name == "degraded")
    assert liveness.recovering is (name == "recovering")
    if name == "degraded":
        assert liveness.degraded_reason == "recovery_budget_exhausted:session_lost"
        assert liveness.evidence == "session_lost"
        assert liveness.recovery_budget_remaining == 0
    if name == "recovering":
        assert liveness.last_recovery_reason == "session_lost"


def test_older_runtime_without_liveness_reports_unknown() -> None:
    client = ReplayClient(_envelope("start_off_mode"), _envelope("poll_off_mode"), _envelope("ack_off_mode"))
    stream = _subscribe(client)

    assert stream.liveness.state is RuntimePlateStreamState.UNKNOWN
    assert stream.liveness.reported is False
    assert stream.consumer_generation is None
    stream.get(timeout=0)
    stream.ack()
    assert stream.liveness.state is RuntimePlateStreamState.UNKNOWN


@pytest.mark.parametrize(
    "liveness",
    [
        "garbage",
        None,
        [],
        {"state": 5},
        {"state": "zombie", "consumer_generation": "two", "subscription_generation": -1},
        {"state": "active", "consumer_generation": True, "inherited": "yes", "degraded_reason": "x" * 10_000},
    ],
)
def test_malformed_or_future_liveness_never_raises(liveness: Any) -> None:
    client = ReplayClient(_with_liveness("start", liveness))
    stream = _subscribe(client, consumer_fencing=True)

    report = stream.liveness
    if isinstance(liveness, dict) and liveness.get("state") == "active":
        assert report.state is RuntimePlateStreamState.ACTIVE
        assert report.inherited is None
        assert report.degraded_reason is None
    else:
        assert report.state is RuntimePlateStreamState.UNKNOWN
    if isinstance(liveness, dict) and liveness.get("state") == "zombie":
        # A newer runtime's state is kept verbatim for diagnostics.
        assert report.reported_state == "zombie"
    assert report.consumer_generation is None
    assert report.subscription_generation is None
    # No trustworthy generation, so fencing cannot engage.
    assert stream.consumer_generation is None


# ── consumer generation (ownership fencing) ─────────────────────────────────


def test_without_fencing_the_wire_is_exactly_the_legacy_one() -> None:
    client = ReplayClient(_envelope("start"), _envelope("poll_event"), _envelope("ack"), _envelope("stop"))
    with _subscribe(client) as stream:
        stream.get(timeout=0)
        stream.ack()

    assert client.operations == ["plateStreamStart", "plateStreamPoll", "plateStreamAck", "plateStreamStop"]
    assert not any("consumerGeneration" in job for job in client.jobs)
    assert stream.consumer_generation is None
    # Start, ack and stop keep the client-default deadline (no new wire field).
    assert client.options[0] == client.options[2] == client.options[3] == {"timeout_ms": None, "total_timeout_ms": None}


def test_fencing_adopts_the_runtime_minted_generation_on_poll_ack_and_stop() -> None:
    generation = FIXTURE["start_reattach"]["result"]["liveness"]["consumer_generation"]
    client = ReplayClient(_envelope("start_reattach"), _envelope("poll_replay"), _envelope("ack"), _envelope("stop"))
    with _subscribe(client, consumer_fencing=True) as stream:
        assert stream.consumer_generation == generation
        stream.get(timeout=0)
        stream.ack()

    assert "consumerGeneration" not in client.jobs[0]  # the runtime mints it on start
    assert [job.get("consumerGeneration") for job in client.jobs[1:]] == [generation] * 3


def test_fencing_against_an_off_mode_runtime_sends_nothing() -> None:
    client = ReplayClient(_envelope("start_off_mode"), _envelope("poll_off_mode"), _envelope("stop_off_mode"))
    stream = _subscribe(client, consumer_fencing=True)
    stream.get(timeout=0)
    stream.close(discard_unacked=True)

    assert not any("consumerGeneration" in job for job in client.jobs)


@pytest.mark.parametrize("stale", ["poll_stale", "ack_stale"])
def test_stale_rejection_is_typed_terminal_and_never_retried(stale: str) -> None:
    envelopes = [_envelope("start"), _envelope("poll_event")] if stale == "ack_stale" else [_envelope("start")]
    client = ReplayClient(*envelopes, _envelope(stale))
    stream = _subscribe(client, consumer_fencing=True)
    if stale == "ack_stale":
        stream.get(timeout=0)

    with pytest.raises(RuntimeStaleConsumerError) as raised:
        stream.ack() if stale == "ack_stale" else stream.get(timeout=0)

    assert raised.value.kind == RuntimeErrorKind.STALE_CONSUMER
    assert isinstance(raised.value, RuntimeRemoteError)
    assert stream.superseded is True
    assert stream.closed is True
    sent = len(client.jobs)
    stream.close()  # the successor owns the subscription: nothing is sent
    with pytest.raises(RuntimeError, match="closed"):
        stream.get(timeout=0)
    assert len(client.jobs) == sent


def test_stale_stop_destroys_nothing_and_close_treats_it_as_released() -> None:
    client = ReplayClient(_envelope("start"), _envelope("stop_stale"), _envelope("start"), _envelope("stop_stale"))
    stream = _subscribe(client, consumer_fencing=True)
    with pytest.raises(RuntimeStaleConsumerError):
        stream.stop()
    assert stream.superseded is True

    closing = _subscribe(client, consumer_fencing=True)
    closing.close()  # no raise: a superseded handle has nothing left to release
    assert closing.superseded is True
    assert closing.closed is True


def test_legacy_runtime_stale_message_is_typed_only_for_a_fenced_stream() -> None:
    legacy = {
        "protocol": 2,
        "id": "x",
        "ok": False,
        "error": {"kind": "operation_error", "message": "plate stream belongs to a newer consumer"},
    }
    fenced = _subscribe(ReplayClient(_envelope("start"), copy.deepcopy(legacy)), consumer_fencing=True)
    with pytest.raises(RuntimeStaleConsumerError):
        fenced.get(timeout=0)

    unfenced = _subscribe(ReplayClient(_envelope("start"), copy.deepcopy(legacy)))
    with pytest.raises(RuntimeRemoteError) as raised:
        unfenced.get(timeout=0)
    assert not isinstance(raised.value, RuntimeStaleConsumerError)
    assert raised.value.kind == "operation_error"


# ── detach vs stop vs close ─────────────────────────────────────────────────


def test_detach_leaves_the_subscription_and_pending_delivery_in_the_runtime() -> None:
    client = ReplayClient(
        _envelope("start"), _envelope("poll_event"), _envelope("start_reattach"), _envelope("poll_replay")
    )
    first = _subscribe(client)
    delivered = first.get(timeout=0)
    first.detach()

    assert first.closed is True
    assert first.detached is True
    assert client.operations == ["plateStreamStart", "plateStreamPoll"]  # detach is local only
    with pytest.raises(RuntimeError, match="closed"):
        first.ack()

    second = _subscribe(client)
    assert second.liveness.inherited is True
    assert second.get(timeout=0) == delivered  # the runtime replays the unacked delivery


def test_stop_destroys_even_with_a_pending_delivery() -> None:
    client = ReplayClient(_envelope("start"), _envelope("poll_event"), _envelope("stop"))
    stream = _subscribe(client)
    stream.get(timeout=0)
    stream.stop()
    stream.stop()  # idempotent once stopped

    assert client.operations == ["plateStreamStart", "plateStreamPoll", "plateStreamStop"]
    assert stream.closed is True
    assert stream.detached is False


def test_stop_after_detach_is_refused_without_io() -> None:
    client = ReplayClient(_envelope("start"))
    stream = _subscribe(client)
    stream.detach()
    with pytest.raises(RuntimeError, match="detached"):
        stream.stop()
    assert client.operations == ["plateStreamStart"]


def test_close_keeps_its_backward_compatible_choice() -> None:
    clean = ReplayClient(_envelope("start"), _envelope("poll_event"), _envelope("ack"), _envelope("stop"))
    stream = _subscribe(clean)
    stream.get(timeout=0)
    stream.ack()
    stream.close()
    assert clean.operations[-1] == "plateStreamStop"
    assert stream.detached is False

    pending = ReplayClient(_envelope("start"), _envelope("poll_event"))
    stream = _subscribe(pending)
    stream.get(timeout=0)
    stream.close()
    assert pending.operations[-1] == "plateStreamPoll"
    assert stream.detached is True

    discard = ReplayClient(_envelope("start"), _envelope("poll_event"), _envelope("stop"))
    stream = _subscribe(discard)
    stream.get(timeout=0)
    stream.close(discard_unacked=True)
    assert discard.operations[-1] == "plateStreamStop"


# ── bounded shutdown ────────────────────────────────────────────────────────


def test_stop_close_and_ack_accept_an_absolute_exchange_bound() -> None:
    client = ReplayClient(_envelope("start"), _envelope("poll_event"), _envelope("ack"), _envelope("stop"))
    stream = _subscribe(client)
    stream.get(timeout=0)
    stream.ack(timeout_ms=4_000)
    stream.close(timeout_ms=5_000)

    assert client.options[2] == {"timeout_ms": None, "total_timeout_ms": 4_000}
    assert client.options[3] == {"timeout_ms": None, "total_timeout_ms": 5_000}
    assert client.deadlines[2] == 4.0
    assert client.deadlines[3] == 5.0


def test_invalid_stop_bound_is_rejected_before_any_io() -> None:
    client = ReplayClient(_envelope("start"))
    stream = _subscribe(client)
    with pytest.raises(ValueError, match="timeout"):
        stream.stop(timeout_ms=10)
    assert client.operations == ["plateStreamStart"]
    assert stream.closed is False


def test_stop_against_a_silent_runtime_fails_within_its_bound() -> None:
    """A runtime that accepts but never answers cannot hold a shutdown open."""
    with tempfile.TemporaryDirectory(prefix="pytvt-") as directory:
        path = Path(directory) / "runtime.sock"
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        server.bind(str(path))
        server.listen(4)
        accepted: list[socket.socket] = []
        stop_serving = threading.Event()

        def serve() -> None:
            server.settimeout(0.1)
            while not stop_serving.is_set():
                try:
                    connection, _ = server.accept()
                except TimeoutError:
                    continue
                accepted.append(connection)  # read nothing, answer nothing

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        try:
            client = SyncRuntimeClient(socket_path=path, timeout_ms=30_000)
            stream = RuntimePlateEventStream(
                client=client,
                credentials={"ip": "192.0.2.10", "port": 6036, "username": "admin", "password": "secret"},
                stream_id=STREAM_ID,
                subscriptions=(),
                stats=None,  # type: ignore[arg-type]
                acknowledged_delivery=True,
            )
            started = time.monotonic()
            with pytest.raises(RuntimeClientError, match="socket exchange failed"):
                stream.stop(timeout_ms=1_000)
            assert time.monotonic() - started < 2.0
            assert stream.closed is False  # an unproven stop never claims success
        finally:
            stop_serving.set()
            thread.join(timeout=2)
            for connection in accepted:
                connection.close()
            server.close()


def test_recorded_fixture_is_the_runtime_contract() -> None:
    """Guard against a hand-edited fixture drifting from the runtime recording."""
    assert FIXTURE["poll_stale"]["error"] == {
        "kind": "stale_consumer",
        "message": "plate stream belongs to a newer consumer",
    }
    assert FIXTURE["stop_stale"]["error"]["kind"] == "stale_consumer"
    assert "liveness" not in FIXTURE["start_off_mode"]["result"]
    assert FIXTURE["_generations"] == {"new": 2, "old": 1, "sequence": 1}


def test_lifecycle_types_are_public() -> None:
    import pytvt

    for name in ("RuntimePlateLiveness", "RuntimePlateStreamState", "RuntimeStaleConsumerError"):
        assert name in pytvt.__all__
        assert getattr(pytvt, name) is globals()[name]
