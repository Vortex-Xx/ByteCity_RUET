import json
import os

from tests.runtime.helpers import run
from tools.replay import replay

FIXTURE = os.path.join(os.path.dirname(__file__), "..", "..", "fixtures", "Night_Watch_Night_0.json")


def test_night0_replay_matches_every_delivery():
    with open(FIXTURE, encoding="utf-8") as f:
        night = json.load(f)

    async def body(c):
        results = await replay(night, c.post)
        bad = [(seq, d) for seq, d in results if d]
        assert not bad, bad
        assert len(results) == 7

    run(body)


def test_night0_is_deterministic_across_two_runs():
    with open(FIXTURE, encoding="utf-8") as f:
        night = json.load(f)

    async def body(c):
        a = await replay(night, c.post)
        b = await replay(night, c.post)
        assert a == b

    run(body)
