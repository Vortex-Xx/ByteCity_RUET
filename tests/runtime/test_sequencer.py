"""Out-of-order, gap give-up, duplicates, payload mismatch, stale seq, 422 turns."""
import asyncio
import time

from tests.runtime.helpers import (
    ACK, cashout, end, login, new_sid, rules_update, ruleset, run, salary, start, transfer,
)


def test_out_of_order_wave_is_processed_in_seq_order():
    async def body(c):
        sid = new_sid()
        assert await c.post(start(sid)) == (200, ACK)
        # 3 arrives before 2: 3 (balance check) must see 2's credit
        r = await c.all([cashout(sid, 3, 150000), salary(sid, 2, 60000)], stagger=0.05)
        (s3, b3), (s2, b2) = r
        assert (s2, b2["balance_after"]) == (200, 160000)
        assert (s3, b3["decision"], b3["balance_after"]) == (200, "APPROVE", 10000)
    run(body)


def test_dropped_seq_is_given_up_after_gap_timeout_and_late_copy_is_stale():
    async def body(c):
        sid = new_sid()
        await c.post(start(sid, gap_ms=300))
        t0 = time.monotonic()
        s, b = await c.post(cashout(sid, 3, 1000))  # seq 2 never comes
        waited = time.monotonic() - t0
        assert s == 200 and b["balance_after"] == 99000
        assert 0.25 <= waited < 2.0
        assert await c.post(login(sid, 2)) == (409, {"error": "STALE_SEQ"})
    run(body)


def test_several_gaps_each_given_up():
    async def body(c):
        sid = new_sid()
        await c.post(start(sid, gap_ms=200))
        r = await c.all([cashout(sid, 5, 1), cashout(sid, 3, 1)])
        assert [x[0] for x in r] == [200, 200]
        assert r[0][1]["balance_after"] == 99998
        assert (await c.post(login(sid, 2)))[0] == 409
        assert (await c.post(login(sid, 4)))[0] == 409
    run(body)


def test_duplicate_after_processing_returns_identical_bytes_even_after_rules_change():
    async def body(c):
        sid = new_sid()
        await c.post(start(sid, rules=ruleset("T-HOLD-BIG")))
        first = await c.post_raw(transfer(sid, 2, 20000))
        await c.post(rules_update(sid, 3, ruleset()))
        dup = transfer(sid, 2, 20000)
        dup["received_at"] = "2026-12-10T23:59:59+06:00"  # received_at is not identity
        again = await c.post_raw(dup)
        assert first == again
        assert b'"HOLD"' in first[1]
    run(body)


def test_duplicate_in_flight_gets_same_answer():
    async def body(c):
        sid = new_sid()
        await c.post(start(sid, gap_ms=300))
        # two copies of seq 3 wait behind seq 2, then 2 arrives
        r = await c.all([cashout(sid, 3, 500), cashout(sid, 3, 500), login(sid, 2)], stagger=0.02)
        assert r[0] == r[1]
        assert r[0][1]["balance_after"] == 99500
    run(body)


def test_payload_mismatch_after_and_during_processing():
    async def body(c):
        sid = new_sid()
        await c.post(start(sid))
        await c.post(cashout(sid, 2, 500))
        assert await c.post(cashout(sid, 2, 501)) == (409, {"error": "PAYLOAD_MISMATCH"})
        # in flight: seq 4 buffered behind 3, a different seq 4 arrives
        task = asyncio.ensure_future(c.post(cashout(sid, 4, 100)))
        await asyncio.sleep(0.05)
        assert await c.post(cashout(sid, 4, 200)) == (409, {"error": "PAYLOAD_MISMATCH"})
        await c.post(login(sid, 3))
        assert (await task)[1]["balance_after"] == 99400
    run(body)


def test_invalid_event_does_not_take_its_turn():
    async def body(c):
        sid = new_sid()
        await c.post(start(sid))
        bad = cashout(sid, 2, 500)
        del bad["agent_id"]
        assert await c.post(bad) == (400, {"error": "MISSING_FIELD"})
        s, b = await c.post(cashout(sid, 2, 500))
        assert s == 200 and b["balance_after"] == 99500
    run(body)


def test_compilation_failure_takes_turn_and_duplicates_repeat_422():
    async def body(c):
        sid = new_sid()
        await c.post(start(sid, rules=ruleset("T-HOLD-BIG")))
        bad = rules_update(sid, 2, ruleset("UNKNOWN-RULE"))
        assert await c.post(bad) == (422, {"error": "COMPILATION_FAILED"})
        assert await c.post(bad) == (422, {"error": "COMPILATION_FAILED"})
        # previous ruleset stays in force
        s, b = await c.post(transfer(sid, 3, 20000))
        assert b["decision"] == "HOLD" and b["matched_rules"] == ["T-HOLD-BIG"]
    run(body)


def test_failed_session_start_uses_default_of_its_ruleset():
    async def body(c):
        sid = new_sid()
        rs = ruleset("UNKNOWN-RULE", default=("HOLD", "NONE"))
        assert await c.post(start(sid, rules=rs)) == (422, {"error": "COMPILATION_FAILED"})
        s, b = await c.post(cashout(sid, 2, 100))
        assert (s, b["decision"], b["reason_codes"], b["matched_rules"]) == (200, "HOLD", ["NONE"], [])
        assert b["facts"] == {} and b["balance_after"] == 99900
        assert await c.post(end(sid, 3)) == (200, ACK)
    run(body)


def test_unknown_session():
    async def body(c):
        assert await c.post(login(new_sid(), 2)) == (400, {"error": "UNKNOWN_SESSION"})
    run(body)


def test_session_start_duplicate_and_mismatch():
    async def body(c):
        sid = new_sid()
        st = start(sid)
        assert await c.post(st) == (200, ACK)
        assert await c.post(st) == (200, ACK)
        other = start(sid, cap=9)
        assert await c.post(other) == (409, {"error": "PAYLOAD_MISMATCH"})
    run(body)


def test_slow_compile_is_prefetched_while_buffered():
    """A RULES_UPDATE waiting behind a gap compiles in parallel with the gap wait."""
    from app import rules_adapter
    from tests.runtime import stub_rules

    async def slow_compile(raw):
        await asyncio.sleep(0.4)
        return await stub_rules.compile_ruleset(raw)

    async def body(c):
        old = rules_adapter.compile_ruleset
        rules_adapter.compile_ruleset = slow_compile
        rules_adapter.clear_cache()
        try:
            sid = new_sid()
            await c.post(start(sid, gap_ms=400))
            t0 = time.monotonic()
            s, _ = await c.post(rules_update(sid, 3, ruleset(version="R-slow")))  # seq 2 lost
            assert s == 200
            assert time.monotonic() - t0 < 0.75  # 0.4 gap + 0.4 compile would be >= 0.8 if serial
        finally:
            rules_adapter.compile_ruleset = old
    run(body)
