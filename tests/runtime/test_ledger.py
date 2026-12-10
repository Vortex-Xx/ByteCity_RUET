"""Pipeline steps 1-7, holds, capacity, verdicts, freeze, INTERNAL, concurrency, isolation."""
import asyncio

from tests.runtime.helpers import (
    ACK, cashout, new_sid, ruleset, run, salary, start, transfer, verdict,
)

TWO = [{"account_id": "A-1", "customer_id": "C-1", "balance": 100000},
       {"account_id": "A-2", "customer_id": "C-2", "balance": 0}]


def test_rush_of_30_withdrawals_never_overdraws_and_follows_seq():
    async def body(c):
        sid = new_sid()
        await c.post(start(sid, accounts=[{"account_id": "A-1", "customer_id": "C-1",
                                           "balance": 10000}]))
        evs = [cashout(sid, s, 1000) for s in range(2, 32)]  # 30 x 1000 against 10000
        evs.reverse()  # worst case: all arrive in reverse
        r = await c.all(evs)
        by_seq = {e["seq"]: b for e, (_, b) in zip(evs, r)}
        approved = [s for s in sorted(by_seq) if by_seq[s]["decision"] == "APPROVE"]
        assert approved == list(range(2, 12))
        for s in range(12, 32):
            assert by_seq[s]["reason_codes"] == ["INSUFFICIENT_FUNDS"]
            assert by_seq[s]["balance_after"] == 0
            assert "facts" not in by_seq[s]
    run(body)


def test_money_in_and_system_declines_have_no_facts():
    async def body(c):
        sid = new_sid()
        await c.post(start(sid))
        s, b = await c.post(salary(sid, 2, 5000))
        assert b == {**b, "decision": "APPROVE", "reason_codes": ["NONE"], "matched_rules": [],
                     "actions": [], "balance_after": 105000}
        assert "facts" not in b and isinstance(b["explanation"], str)
        s, b = await c.post(cashout(sid, 3, 200000))
        assert b["decision"] == "DECLINE" and b["reason_codes"] == ["INSUFFICIENT_FUNDS"]
        assert b["balance_after"] == 105000
    run(body)


def test_hold_reserves_and_verdicts_release_or_capture():
    async def body(c):
        sid = new_sid()
        await c.post(start(sid, rules=ruleset("T-HOLD-BIG")))
        s, b = await c.post(transfer(sid, 2, 20000))
        assert (b["decision"], b["reason_codes"], b["balance_after"]) == ("HOLD", ["MULE_ACTIVITY"], 80000)
        s, b = await c.post(transfer(sid, 3, 30000))
        assert b["balance_after"] == 50000
        assert await c.post(verdict(sid, 4, 2, "FRAUD")) == (200, ACK)  # release 20000
        assert await c.post(verdict(sid, 5, 3, "LEGIT")) == (200, ACK)  # capture 30000
        assert await c.post(verdict(sid, 6, 2, "LEGIT")) == (200, ACK)  # already resolved: no effect
        s, b = await c.post(cashout(sid, 7, 1))
        assert b["balance_after"] == 69999
    run(body)


def test_verdicts_without_money_effect():
    async def body(c):
        sid = new_sid()
        await c.post(start(sid))
        await c.post(transfer(sid, 2, 1000))  # APPROVE, not a hold
        for i, ref in enumerate([2, 99, 1]):  # non-HOLD, future, non-money
            assert await c.post(verdict(sid, 3 + i, ref, "FRAUD")) == (200, ACK)
        s, b = await c.post(cashout(sid, 6, 1))
        assert b["balance_after"] == 98999
    run(body)


def test_hold_capacity_per_dhaka_hour():
    async def body(c):
        sid = new_sid()
        await c.post(start(sid, rules=ruleset("T-HOLD-BIG"), cap=2))
        out = []
        for seq, minute in [(2, 1), (3, 2), (4, 3), (5, 59), (6, 61)]:  # 22:01..22:59, then 23:01
            out.append((await c.post(transfer(sid, seq, 10000, minute=minute)))[1])
        assert [b["decision"] for b in out] == ["HOLD", "HOLD", "APPROVE", "APPROVE", "HOLD"]
        assert out[2]["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"]
        assert out[2]["matched_rules"] == ["T-HOLD-BIG"]
        assert out[2]["balance_after"] == 70000  # approved -> debited
        # resolving a hold never gives capacity back
        await c.post(verdict(sid, 7, 2, "FRAUD", minute=62))
        b = (await c.post(transfer(sid, 8, 10000, minute=63)))[1]
        assert b["decision"] == "HOLD"  # 23:xx bucket has 1 used of 2
        b = (await c.post(transfer(sid, 9, 10000, minute=64)))[1]
        assert b["decision"] == "APPROVE"
    run(body)


def test_freeze_declines_later_money_out_but_credits_still_land():
    async def body(c):
        sid = new_sid()
        await c.post(start(sid, rules=ruleset("T-DECLINE-HUGE")))
        s, b = await c.post(transfer(sid, 2, 60000))
        assert b["decision"] == "DECLINE" and b["actions"] == [{"type": "FREEZE", "account_id": "A-1"}]
        assert b["balance_after"] == 100000
        s, b = await c.post(cashout(sid, 3, 10))
        assert (b["decision"], b["reason_codes"], b["matched_rules"], b["actions"]) == \
            ("DECLINE", ["ACCOUNT_FROZEN"], [], [])
        assert "facts" not in b
        s, b = await c.post(salary(sid, 4, 500))
        assert b["decision"] == "APPROVE" and b["balance_after"] == 100500
    run(body)


def test_internal_transfer_credits_receiver_on_approve_and_on_legit_only():
    async def body(c):
        sid = new_sid()
        await c.post(start(sid, rules=ruleset("T-HOLD-BIG"), accounts=TWO))
        await c.post(transfer(sid, 2, 5000, rail="INTERNAL", payee="A-2"))  # approve
        await c.post(transfer(sid, 3, 20000, rail="INTERNAL", payee="A-2"))  # hold
        b = (await c.post(salary(sid, 4, 1, account="A-2")))[1]
        assert b["balance_after"] == 5001
        await c.post(verdict(sid, 5, 3, "LEGIT"))
        b = (await c.post(salary(sid, 6, 1, account="A-2")))[1]
        assert b["balance_after"] == 25002
    run(body)


def test_fraud_verdict_marks_payee_confirmed_fraud():
    async def body(c):
        sid = new_sid()
        await c.post(start(sid, rules=ruleset("T-DECLINE-FRAUDPAYEE")))
        b = (await c.post(transfer(sid, 2, 100, payee="X-BAD")))[1]
        assert b["decision"] == "APPROVE"
        assert b["facts"] == {"counterparty.confirmed_fraud": False}
        await c.post(verdict(sid, 3, 2, "FRAUD"))
        b = (await c.post(transfer(sid, 4, 100, payee="X-BAD")))[1]
        assert b["decision"] == "DECLINE" and b["facts"] == {"counterparty.confirmed_fraud": True}
    run(body)


def test_sessions_are_isolated_when_interleaved():
    async def body(c):
        sids = [new_sid() for _ in range(4)]
        for sid in sids:
            await c.post(start(sid))
        evs = []
        for i, sid in enumerate(sids):
            evs += [cashout(sid, s, 1000 * (i + 1)) for s in range(2, 12)]
        r = await c.all(evs)
        last = {}
        for e, (_, b) in zip(evs, r):
            if e["seq"] == 11:
                last[e["session_id"]] = b["balance_after"]
        assert [last[s] for s in sids] == [90000, 80000, 70000, 60000]
    run(body)


def test_unknown_account_and_unknown_internal_payee():
    async def body(c):
        sid = new_sid()
        await c.post(start(sid))
        assert await c.post(cashout(sid, 2, 1, account="A-404")) == (400, {"error": "UNKNOWN_ACCOUNT"})
        bad = transfer(sid, 2, 1, rail="INTERNAL", payee="A-404")
        assert await c.post(bad) == (400, {"error": "UNKNOWN_ACCOUNT"})
        ok = transfer(sid, 2, 1, rail="NPSB", payee="A-404")  # external rail: payee not checked
        assert (await c.post(ok))[0] == 200
    run(body)


def test_health():
    async def body(c):
        r = await c.c.get("/health")
        assert r.status_code == 200 and r.json() == {"status": "ok"}
    run(body)
