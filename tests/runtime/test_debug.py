"""P2-3 /debug/session/{id}: hidden unless DEBUG_SECRET is set and sent; read-only."""
from tests.runtime.helpers import cashout, end, new_sid, run, start


def test_debug_is_404_without_secret_configured(monkeypatch):
    monkeypatch.delenv("DEBUG_SECRET", raising=False)
    sid = new_sid()

    async def body(c):
        await c.post(start(sid))
        r = await c.c.get(f"/debug/session/{sid}", headers={"x-debug-secret": ""})
        assert r.status_code == 404

    run(body)


def test_debug_wrong_secret_is_404_right_secret_shows_timeline(monkeypatch):
    monkeypatch.setenv("DEBUG_SECRET", "s3cret")
    sid = new_sid()

    async def body(c):
        assert (await c.post(start(sid)))[0] == 200
        st, b = await c.post(cashout(sid, 2, 100))
        assert st == 200
        await c.post(end(sid, 3))
        assert (await c.c.get(f"/debug/session/{sid}", headers={"x-debug-secret": "nope"})).status_code == 404
        assert (await c.c.get(f"/debug/session/{sid}")).status_code == 404
        r = await c.c.get(f"/debug/session/{sid}", headers={"x-debug-secret": "s3cret"})
        assert r.status_code == 200
        snap = r.json()
        assert snap["ended"] is True
        assert [row["seq"] for row in snap["timeline"]] == [1, 2, 3]
        assert snap["timeline"][1]["decision"] == b["decision"]
        assert snap["timeline"][1]["type"] == "MFS_CASHOUT"
        r2 = await c.c.get("/debug/session/S-none", headers={"x-debug-secret": "s3cret"})
        assert r2.status_code == 404
        # reading it changes nothing: a duplicate still replays the stored body
        assert (await c.post(cashout(sid, 2, 100))) == (st, b)

    run(body)
