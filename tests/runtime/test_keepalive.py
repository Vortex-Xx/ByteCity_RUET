import asyncio

from app import keepalive


def test_disabled_without_url(monkeypatch):
    monkeypatch.delenv("KEEPALIVE_URL", raising=False)

    async def body():
        assert keepalive.start() is None
    asyncio.run(body())


def test_rejects_non_http_url(monkeypatch):
    monkeypatch.setenv("KEEPALIVE_URL", "file:///etc/passwd")

    async def body():
        assert keepalive.start() is None
    asyncio.run(body())


def test_loop_pings_and_survives_failures(monkeypatch):
    calls = []

    def fake_ping(url):
        calls.append(url)
        if len(calls) == 2:
            raise OSError("network blip")
        return 200

    monkeypatch.setattr(keepalive, "_ping", fake_ping)

    async def body():
        task = asyncio.create_task(keepalive.run("https://x/health", 0.01))
        await asyncio.sleep(0.2)
        task.cancel()
    asyncio.run(body())
    assert len(calls) >= 4  # kept going after the failure
