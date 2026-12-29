"""Split-loop qualification on one synthetic stream. No sockets or sender."""

import asyncio
import hashlib
from dataclasses import replace

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.proxon_hesp.bde_journal import BdeJournal
from custom_components.proxon_hesp.hesp import bde_window
from tests.test_bde_control_entities import GRANTS, REF, create_entry, ids
from tests.test_bde_ha_replay import cycle, replay
from tests.test_bde_transaction import BOOST, COMFORT, NEXT, TRIGGER, frame, reply
from tools.p2_handoff import BoostTrial, TrialConnection, TrialWaiter

STEPS = ("preset", "baseline", "set", "readback")
FIRST = 100 + 4 * 4.9


@pytest.fixture(autouse=True)
def shape(monkeypatch):
    headers = b"".join(f[:-2] if f[0] == 0x10 else f[:8] for f in cycle(COMFORT))
    monkeypatch.setattr(bde_window, "_SIGNATURE", hashlib.sha256(headers).hexdigest())


class Replay:
    def __init__(self, desired=True):
        self.now = 99.95
        self.trial = BoostTrial(desired, self.now, clock=lambda: self.now)
        self.before, self.after = (COMFORT, BOOST) if desired else (BOOST, COMFORT)

    def incoming(self, at, data):
        self.now = at + 0.00005
        delivery = self.trial.receive(data, at)
        assert delivery is not None, self.trial.result()
        return delivery

    def process(self, delivery, delay=0.0004):
        self.now = delivery.arrived + delay
        self.trial.processed(delivery, current=True)

    def rotation(
        self, turn, state, *, answer=None, pause=0, hold_last=False, sample_age=0.0001
    ):
        pending = []
        for i, data in enumerate(cycle(state)):
            at = 100 + turn * 4.9 + (i // 2 * 100 + i % 2 * 80) / 1000
            delivery = self.incoming(at, data)
            if pause and i >= 10 and at < 100 + turn * 4.9 + 0.5 + pause:
                pending.append(delivery)
                continue
            for older in pending:
                self.trial.processed(older, current=True)
            pending.clear()
            if hold_last and i == 97:
                return delivery
            self.process(delivery)
            if i == 97 and sample_age is not None:
                self.now = delivery.arrived + 0.020 - sample_age
                assert self.trial.sample(delivery, quiet=lambda: True)
            if i == 0 and answer is not None:
                assert delivery.step == STEPS[turn - 4]
                self.now = delivery.arrived + 0.0009
                self.trial.finish(delivery, quiet=True)
                self.process(self.incoming(at + 0.021, answer))
            else:
                assert not delivery.step

    def prepare(self, **kw):
        for turn in range(3):
            self.rotation(turn, self.before)
        return self.rotation(3, self.before, **kw)


@pytest.mark.parametrize("kind", ["early", "busy", "late", "missing", "copy", "cancel"])
def test_probe_must_observe_current_empty_reader_after_minimum_lead(kind):
    r = Replay()
    request = r.prepare(hold_last=True)
    r.process(request)
    r.now = request.arrived + {"early": 0.013999, "late": 0.024001}.get(kind, 0.019)

    def quiet():
        if kind == "cancel":
            r.trial.cancel()
        return kind != "busy"

    if kind != "missing":
        assert not r.trial.sample(
            replace(request) if kind == "copy" else request, quiet=quiet
        )
    at = max(FIRST, r.now)
    r.now = at + 0.00005
    assert r.trial.receive(TRIGGER, FIRST) is None
    # A probe later than 24 ms already breaks the processing timeline.
    reason = {"cancel": "cancelled", "late": "transaction"}.get(kind, "no_empty_sample")
    assert r.trial.result() == ((), reason)
    assert not r.trial.sample(request, quiet=lambda: True)


@pytest.mark.parametrize("cost", [0.000099, 0.0001, 0.0002])
def test_empty_probe_cost_is_part_of_last_approval(cost):
    r = Replay()
    request = r.prepare(hold_last=True)
    r.process(request)
    r.now = FIRST - 0.0014
    first = r.now

    def slow_check():
        r.now += 0.001
        return True

    assert r.trial.sample(request, quiet=slow_check)
    assert not r.trial.sample(request, quiet=lambda: False)
    d = r.incoming(FIRST, TRIGGER)
    assert d.empty_at == first
    assert not r.trial.sample(request, quiet=lambda: True)
    r.process(d, 0.00007)
    r.now = FIRST + cost
    r.trial.finish(d, quiet=True)
    if cost < 0.0001:
        assert r.trial.result() == (("preset",), "incomplete")
    else:
        assert r.trial.result() == ((), "receiver_late")


@pytest.mark.parametrize("desired", [True, False])
def test_stale_wake_cannot_supply_a_new_attempt_with_a_probe(desired):
    r = Replay(desired)
    old = r.prepare(hold_last=True)
    r.process(old)
    r.now = FIRST - 0.0003
    assert r.trial.sample(old, quiet=lambda: True)
    r.trial.cancel()
    current = Replay(desired)
    current.prepare(sample_age=None)
    current.now = FIRST - 0.0002
    assert not r.trial.sample(old, quiet=lambda: True)
    assert r.trial.expires_in() is None
    assert not current.trial.sample(old, quiet=lambda: True)
    current.now = FIRST
    assert current.trial.receive(TRIGGER, FIRST) is None
    assert current.trial.result() == ((), "no_empty_sample")


def test_empty_confirmation_cannot_pass_over_a_stalled_ha_queue():
    r = Replay()
    r.prepare(sample_age=0.0011)
    d = r.incoming(FIRST, TRIGGER)
    r.process(d, 0.00045)
    assert r.trial.result() == ((), "ha_late")
    r.trial.finish(d, quiet=True)
    assert r.trial.cancel().steps == ()


def _attempt_set():
    r = Replay()
    r.prepare()
    r.rotation(4, COMFORT, answer=reply(0x195, 30))
    r.rotation(5, COMFORT, answer=reply(0x19A, False), sample_age=0.0011)
    d = r.incoming(FIRST + 9.8, TRIGGER)
    r.process(d, 0.0002)
    r.trial.finish(d, quiet=True)
    assert r.trial.result() == (STEPS[:3], "incomplete")
    return r, d


@pytest.mark.parametrize("closing", [True, False])
@pytest.mark.parametrize("event", ["missing", "late", "timely"])
def test_split_boundaries_include_pre_delivery_delay(closing, event):
    r, d = _attempt_set()
    ack = frame("13c000", 0x19A)
    if closing:
        r.process(r.incoming(d.arrived + 0.021, ack))
        # A wake for the superseded ACK deadline sees the new closing limit.
        r.now = d.empty_at + 0.061
        assert r.trial.expires_in() == pytest.approx(0.039050001)
    last = d.empty_at + (0.100 if closing else 0.060 - 1e-9)
    r.now = last + 0.00005
    assert r.trial.expires_in() == 1e-9
    r.now += 1e-9
    if event == "missing":
        assert r.trial.expires_in() is None
        assert r.trial.result() == (STEPS[:3], "silence")
    else:
        at = last + (1e-9 if event == "late" else 0)
        r.now = at + 0.00005
        packet = r.trial.receive(NEXT if closing else ack, at)
        assert (packet is None) == (event == "late")
        if event == "late":
            assert r.trial.result() == (STEPS[:3], "transaction")
    outcome = r.trial.cancel()
    assert outcome.status == "unconfirmed"
    assert outcome.missing == (
        "cyclic_values" if closing and event == "timely" else "acknowledgement"
    )


def test_silence_timer_tracks_connection_and_regular_traffic_only_until_close():
    r = Replay()
    assert r.trial.expires_in() == 90
    r.process(r.incoming(100, TRIGGER))
    r.process(r.incoming(100.08, NEXT))
    r.now = 100.3501
    assert r.trial.expires_in() == pytest.approx(0.079950001)
    r.now = 100.430050001
    assert r.trial.expires_in() is None
    assert r.trial.result() == ((), "silence")
    assert r.trial.cancel().status == "aborted"
    r = Replay()
    r.now += 90
    assert r.trial.expires_in() is None
    assert r.trial.result() == ((), "expired")


def pending_final_delivery(desired, pause):
    r = Replay(desired)
    r.prepare(pause=pause)
    r.rotation(4, r.before, answer=reply(0x195, 30))
    r.rotation(5, r.before, answer=reply(0x19A, not desired))
    lagging = replace(r.after, controller=r.before.level)
    r.rotation(6, lagging, answer=frame("13c000", 0x19A))
    r.rotation(7, lagging, answer=reply(0x19A, desired))
    assert r.trial.result() == (STEPS, "incomplete")
    for i, raw in enumerate(cycle(r.after)):
        at = 100 + 8 * 4.9 + (i // 2 * 100 + i % 2 * 80) / 1000
        record = r.incoming(at, raw)
        assert not record.step
        if i == 76:
            assert r.trial.result() == (STEPS, "incomplete")
            return r, record
        r.process(record)
    pytest.fail("No final fan feedback")


@pytest.mark.parametrize("desired", [True, False])
@pytest.mark.parametrize("pause", [0, 0.065, 0.222, 0.600])
def test_prior_pause_requires_full_processing_before_first_window(desired, pause):
    r, record = pending_final_delivery(desired, pause)
    r.process(record)
    assert r.trial.result() == (STEPS, "matched")


@pytest.mark.parametrize("desired", [True, False])
def test_new_feedback_before_processing_final_delivery_vetoes_success(desired):
    r, record = pending_final_delivery(desired, 0)
    r.now = record.arrived + 0.0002
    assert r.trial.receive(reply(0x19A, not desired), r.now) is None
    r.process(record)
    assert r.trial.result() == (STEPS, "ambiguous_receive")


@pytest.mark.parametrize("late", [None, 0.014, 0.018])
def test_empty_queue_is_insufficient_after_slow_previous_update(late):
    r = Replay()
    previous = r.prepare(hold_last=True)
    if late is not None:
        r.process(previous, late)
    r.now = FIRST
    assert r.trial.receive(TRIGGER, FIRST) is None
    assert r.trial.result() == ((), "previous_delivery")


@pytest.mark.parametrize("step", [0, 1, 2, 3], ids=STEPS)
@pytest.mark.parametrize(
    ("fault", "reason"),
    [
        ("ha_delay", "ha_late"),
        ("io_delay", "receiver_late"),
        ("budget_delay", "receiver_late"),
        ("revoke", "cancelled"),
        ("rights", "stale_confirmation"),
        ("wrong_delivery", "stale_confirmation"),
        ("missing", "stale_window"),
        ("unread", "stale_window"),
        ("other_connection", "stale_window"),
        ("changed", "ambiguous_receive"),
        ("backwards", "receiver_late"),
    ],
)
def test_every_step_needs_fresh_authorization(step, fault, reason, monkeypatch):
    r = Replay()
    r.prepare()
    if step >= 1:
        r.rotation(4, COMFORT, answer=reply(0x195, 30))
    if step >= 2:
        r.rotation(5, COMFORT, answer=reply(0x19A, False))
    if step >= 3:
        r.rotation(6, BOOST, answer=frame("13c000", 0x19A))
    at = FIRST + step * 4.9
    d = r.incoming(at, TRIGGER)
    assert d.step == STEPS[step]
    if fault != "missing":
        r.now = at + (0.0015 if fault == "ha_delay" else 0.0004)
        r.trial.processed(
            replace(d) if fault == "wrong_delivery" else d, current=fault != "rights"
        )
    if fault == "revoke":
        r.trial.cancel()
    if fault == "changed":
        r.now = at + 0.0005
        assert r.trial.receive(reply(0x19A, True), r.now) is None
    r.now = at + {"backwards": 0.0001, "io_delay": 0.0015}.get(fault, 0.0008)
    if fault == "budget_delay":
        action = r.trial._action
        original = action._send_limit

        def delayed_limit():
            limit = original()
            r.now = at + 0.0015
            return limit

        monkeypatch.setattr(action, "_send_limit", delayed_limit)
    r.trial.finish(
        replace(d) if fault == "other_connection" else d, quiet=fault != "unread"
    )
    # Late confirmation, restored rights and another call never resurrect a step.
    r.trial.processed(d, current=True)
    r.trial.finish(d, quiet=True)
    assert r.trial.result() == (STEPS[:step], reason)


def test_out_of_order_ack_and_return_to_original_value_cannot_hide_intervention():
    r = Replay()
    first, second = cycle(COMFORT)[:2]
    a = r.incoming(100, first)
    b = r.incoming(100.08, second)
    r.trial.processed(b, current=True)
    r.trial.processed(a, current=True)
    assert r.trial.result() == ((), "stale_confirmation")

    r = Replay()
    r.prepare()
    r.rotation(4, COMFORT, answer=reply(0x195, 30))
    r.now = FIRST + 4.9
    assert r.trial.receive(reply(0x19A, True), r.now) is None
    assert r.trial.receive(reply(0x19A, False), r.now + 0.001) is None
    assert r.trial.result() == (("preset",), "transaction")


@pytest.mark.parametrize("desired", [True, False], ids=["on", "off"])
@pytest.mark.parametrize(
    ("boundary", "count", "status", "missing"),
    [
        ("before_processing", 2, "aborted", None),
        ("before_dispatch", 2, "aborted", None),
        ("busy_socket", 2, "aborted", None),
        ("after_dispatch", 3, "unconfirmed", "acknowledgement"),
        ("before_readback", 3, "unconfirmed", "readback"),
        ("before_stage", 4, "unconfirmed", "cyclic_values"),
        ("before_final_processing", 4, "unconfirmed", "unknown"),
        ("after_final_processing", 4, "confirmed", None),
    ],
)
async def test_ordered_cancellation_and_restart(
    hass, tmp_path, desired, boundary, count, status, missing
):
    """Order both sides of each race using a synthetic clock and no writer."""
    hass.config.config_dir = str(tmp_path)
    entry = create_entry(hass, {REF: True, GRANTS["boost"]: True})
    journal = BdeJournal()
    await journal.open(hass, entry)
    await journal.reserve(entry, "boost", desired, not desired)
    original = journal.record

    if boundary in ("before_final_processing", "after_final_processing"):
        r, delivery = pending_final_delivery(desired, 0)
        if boundary == "after_final_processing":
            r.process(delivery)
    else:
        r = Replay(desired)
        r.prepare()
        r.rotation(4, r.before, answer=reply(0x195, 30))
        r.rotation(5, r.before, answer=reply(0x19A, not desired))
        if boundary in ("before_readback", "before_stage"):
            lagging = replace(r.after, controller=r.before.level)
            r.rotation(6, lagging, answer=frame("13c000", 0x19A))
            if boundary == "before_stage":
                r.rotation(7, lagging, answer=reply(0x19A, desired))
                delivery = r.incoming(100 + 8 * 4.9, TRIGGER)
            else:
                delivery = r.incoming(100 + 7 * 4.9, TRIGGER)
                assert delivery.step == "readback"
        else:
            delivery = r.incoming(100 + 6 * 4.9, TRIGGER)
            assert delivery.step == "set"
            if boundary != "before_processing":
                r.process(delivery)
            if boundary in ("busy_socket", "after_dispatch"):
                await asyncio.to_thread(
                    r.trial.finish, delivery, quiet=boundary == "after_dispatch"
                )

    decision = r.trial.cancel()
    assert decision.steps == STEPS[:count]
    assert (decision.status, decision.missing) == (status, missing)
    # Queued approvals, revocation and dispatch must converge on one result.
    r.trial.processed(delivery, current=True)
    await asyncio.to_thread(r.trial.finish, delivery, quiet=True)
    assert r.trial.receive(TRIGGER, r.now + 0.1) is None
    assert r.trial.cancel() is decision
    assert r.trial.result() == (decision.steps, decision.reason)

    # No disk I/O in the dispatch slot. A hard exit before finish must
    # remain blocked even if the simulator already knows no SET took place.
    recovered = BdeJournal()
    await recovered.open(hass, entry)
    assert recovered.blocked and recovered.record == original
    assert recovered.record.missing_confirmation == "unknown"
    await journal.finish(decision.status, decision.missing)
    reopened = BdeJournal()
    await reopened.open(hass, entry)
    assert reopened.record == replace(
        original, status=status, missing_confirmation=missing
    )
    assert reopened.blocked is (status == "unconfirmed")


class LinkedReplay(Replay):
    """Keep simulated device time monotonic across successive HA actions."""

    def __init__(self, desired):
        super().__init__(desired)
        self.offset = 0
        self.link = TrialConnection(clock=lambda: self.now)

    def arm(self, intent):
        self.owner = self.link.arm(
            intent.operation_id, intent.requested, self.now, quiet=True
        )
        self.trial = self.owner.trial

    def incoming(self, at, data):
        arrival = at + self.offset
        self.now = arrival + 0.00005
        item = self.link.stamp(data, arrival)
        assert self.link.admit(item)
        assert item.owner is self.owner and item.delivery is not None
        return item.delivery


@pytest.mark.parametrize("desired", [True, False], ids=["on", "off"])
@pytest.mark.parametrize("reconnect", [True, False], ids=["new-stream", "same-stream"])
@pytest.mark.parametrize("when", ["queued", "processed", "dispatched"])
async def test_late_callbacks_keep_their_own_receiver_and_journal(
    hass, tmp_path, desired, reconnect, when
):
    hass.config.config_dir = str(tmp_path)
    entry = create_entry(hass, {REF: True, GRANTS["boost"]: True})
    journal = BdeJournal()
    await journal.open(hass, entry)
    await journal.reserve(entry, "boost", desired, not desired)
    r = LinkedReplay(desired)
    r.arm(journal.record)
    r.prepare()
    r.rotation(4, r.before, answer=reply(0x195, 30))
    r.rotation(5, r.before, answer=reply(0x19A, not desired))
    old = r.link
    r.now = 100 + 6 * 4.9
    queued = old.stamp(TRIGGER, r.now)
    assert queued.owner is r.owner and queued.delivery.step == "set"
    if when != "queued":
        assert old.admit(queued)
        r.process(queued.delivery)
    if when == "dispatched":
        await asyncio.to_thread(r.trial.finish, queued.delivery, quiet=True)
    if reconnect:
        await asyncio.to_thread(old.close)
        r.link = TrialConnection(clock=lambda: r.now)
        assert not r.link.admit(queued)
        assert old.stamp(reply(0x19A, desired), r.now) is None
        with pytest.raises(ValueError):
            old.arm("replacement", desired, r.now, quiet=True)
    outcome = old.release(queued.owner)
    assert queued.owner.operation_id == journal.record.operation_id
    await journal.finish(outcome.status, outcome.missing)
    if when == "dispatched":
        assert outcome.steps == STEPS[:3]
        assert journal.blocked and outcome.missing == "acknowledgement"
        with pytest.raises(ValueError):
            await journal.reserve(entry, "boost", desired, not desired)
        assert r.link.stamp(TRIGGER, r.now).owner is None
        return
    assert outcome.status == "aborted" and outcome.steps == STEPS[:2]
    if when == "queued" and not reconnect:
        # HA still needs this block for telemetry, but not for a new action.
        with pytest.raises(ValueError):
            old.arm("premature", desired, r.now, quiet=True)
        assert old.admit(queued)
    r.offset = 40
    r.now = 99.95 + r.offset
    await journal.reserve(entry, "boost", desired, not desired)
    r.arm(journal.record)
    assert queued.owner.operation_id != r.owner.operation_id
    r.prepare()
    # Process an old HA callback, a receiver approval and a cancellation
    # after the next operation has already collected timing evidence.
    queued.owner.trial.processed(queued.delivery, current=True)
    await asyncio.to_thread(queued.owner.trial.finish, queued.delivery, quiet=True)
    assert old.release(queued.owner) is None
    if reconnect:
        old.close()
    assert queued.owner.trial.cancel() is outcome
    assert r.trial.result() == ((), "incomplete")
    r.rotation(4, r.before, answer=reply(0x195, 30))
    r.rotation(5, r.before, answer=reply(0x19A, not desired))
    lagging = replace(r.after, controller=r.before.level)
    r.rotation(6, lagging, answer=frame("13c000", 0x19A))
    r.rotation(7, lagging, answer=reply(0x19A, desired))
    for i, data in enumerate(cycle(r.after)[:77]):
        r.process(r.incoming(100 + 8 * 4.9 + (i // 2 * 100 + i % 2 * 80) / 1000, data))
    r.link.close()
    final = r.link.release(r.owner)
    assert final.steps == STEPS and final.status == "confirmed"
    assert r.owner.operation_id == journal.record.operation_id
    await journal.finish(final.status, final.missing)
    assert not journal.blocked


@pytest.mark.parametrize("at", [99.99, 100.0])
def test_bytes_received_before_or_at_arm_cannot_qualify_the_trial(at):
    link = TrialConnection(clock=lambda: 100.0)
    with pytest.raises(ValueError):
        link.arm("busy", True, 99.0, quiet=False)
    with pytest.raises(ValueError):
        link.arm("expired", True, 10.0, quiet=True)
    owner = link.arm("first", True, 99.0, quiet=True)
    with pytest.raises(ValueError):
        link.arm("overlap", False, 99.0, quiet=True)
    item = link.stamp(TRIGGER, at)
    assert item.delivery is None and link.admit(item)
    assert link.release(owner).reason == "ambiguous_receive"


@pytest.mark.parametrize("duplicate", [True, False])
def test_decoder_rejects_duplicate_or_reordered_callbacks(duplicate):
    now = 99.95
    link = TrialConnection(clock=lambda: now)
    owner = link.arm("first", True, 99.0, quiet=True)
    frames = cycle(COMFORT)
    now = 100.0
    first = link.stamp(frames[0], now)
    now += 0.08
    second = link.stamp(frames[1], now)
    assert first.delivery and second.delivery
    assert owner.trial.result() == ((), "incomplete")
    if duplicate:
        assert link.admit(first)
    assert not link.admit(first if duplicate else second)
    assert not link.admit(second)
    assert link.release(owner).reason == "cancelled"


@pytest.mark.parametrize("desired", [True, False], ids=["on", "off"])
@pytest.mark.parametrize("after", [False, True], ids=["before-step", "after-step"])
@pytest.mark.parametrize("stop", ["cancel", "abort"])
async def test_service_stops_its_trial_before_the_next_ha_loop_turn(
    desired, after, stop
):
    r = LinkedReplay(desired)
    waiter = TrialWaiter()

    async def command():
        return await waiter

    task = asyncio.create_task(command())
    await asyncio.sleep(0)
    r.owner = r.link.arm("reserved", desired, r.now, quiet=True)
    r.trial = r.owner.trial
    waiter.bind(r.owner)
    r.prepare()
    r.rotation(4, r.before, answer=reply(0x195, 30))
    r.rotation(5, r.before, answer=reply(0x19A, not desired))
    step = r.incoming(100 + 6 * 4.9, TRIGGER)
    assert step.step == "set"
    r.process(step)
    if after:
        r.trial.finish(step, quiet=True)
    if stop == "abort":
        waiter.set_result(False)
    else:
        assert task.cancel()
    # No await here. An add_done_callback alone would miss this ordering.
    assert not task.done()
    r.trial.finish(step, quiet=True)
    outcome = r.link.release(r.owner)
    assert outcome.status == ("unconfirmed" if after else "aborted")
    assert outcome.steps == STEPS[: 3 if after else 2]
    if stop == "abort":
        assert await task is False
    else:
        with pytest.raises(asyncio.CancelledError):
            await task


@pytest.mark.parametrize("desired", [True, False], ids=["on", "off"])
@pytest.mark.parametrize("stop", ["cancel", "revoke"])
async def test_real_service_interrupts_simulated_step(
    hass, monkeypatch, tmp_path, desired, stop
):
    """Reach the intervention deterministically, independently of local load."""
    hass.config.config_dir = str(tmp_path)
    r = LinkedReplay(desired)
    async with replay(hass, monkeypatch, r.before) as (session, writer, _):
        reserve = session.journal.reserve
        ready = asyncio.Event()
        waiter = TrialWaiter()

        async def reserve_trial(*args):
            nonlocal worker
            worker = asyncio.current_task()
            # Only in the simulator, substitute the wait before the service
            # starts listening for a result. The HA journal is unmodified.
            assert session._action is None and not session.pending.done()
            session.pending = waiter
            await reserve(*args)
            ready.set()

        worker = None
        monkeypatch.setattr(session.journal, "reserve", reserve_trial)
        task = asyncio.create_task(
            hass.services.async_call(
                "switch",
                "turn_on" if desired else "turn_off",
                {"entity_id": ids(hass)["boost"]},
                blocking=True,
            )
        )
        try:
            await asyncio.wait_for(ready.wait(), 3)
            assert session.pending is waiter and session._action is not None
            record = session.journal.record
            assert record.requested is desired and record.unresolved
            r.arm(record)
            waiter.bind(r.owner)
            r.prepare()
            r.rotation(4, r.before, answer=reply(0x195, 30))
            r.rotation(5, r.before, answer=reply(0x19A, not desired))
            step = r.incoming(100 + 6 * 4.9, TRIGGER)
            assert step.step == "set" and session._allowed("boost")
            r.process(step)
            assert r.trial.result() == (STEPS[:2], "incomplete")
            if stop == "cancel":
                assert worker.cancel()
                assert waiter.cancelled()
            else:
                session.runtime.configure_bde_controls(frozenset())
                session.runtime.configure_bde_controls(frozenset({"boost"}))
                assert waiter.result() is False
            # The receiver wakes up before HA can run any cleanup.
            assert not task.done()
            r.trial.finish(step, quiet=True)
            assert r.trial.result() == (STEPS[:2], "cancelled")
            if stop == "cancel":
                with pytest.raises(asyncio.CancelledError):
                    await task
            else:
                with pytest.raises(HomeAssistantError) as error:
                    await task
                assert error.value.translation_key == (
                    "bde_control_aborted"
                    if desired
                    else "bde_control_boost_stop_aborted"
                )
            assert session.journal.record.operation_id == r.owner.operation_id
            assert session.journal.record.status == "aborted"
            assert not session.blocked and session.attempted == 0
            writer.write.assert_not_called()
        finally:
            r.link.close()
            if not task.done():
                session.abort()
                await asyncio.gather(task, return_exceptions=True)
