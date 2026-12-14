from datetime import datetime, timedelta, timezone

import time_machine

from helpers import PASSWORD, last_code, signup


async def start_login(client, outbox):
    email = (await signup(client)).json()["admin_email"]
    r = await client.post("/auth/login", json={"email": email, "password": PASSWORD})
    return r.json()["challenge"], last_code(outbox)


async def verify(client, challenge, code):
    return await client.post("/auth/login/verify", json={"challenge": challenge, "code": code})


async def test_sixth_wrong_code_invalidates_the_code(client, outbox):
    challenge, code = await start_login(client, outbox)
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(5):
        assert (await verify(client, challenge, wrong)).json()["error"]["code"] == "OTP_INVALID"
    r = await verify(client, challenge, wrong)                       # 6th wrong
    assert r.status_code == 429 and r.json()["error"]["code"] == "OTP_LOCKED"
    r = await verify(client, challenge, code)                        # even the right code is dead now
    assert r.json()["error"]["code"] == "CHALLENGE_INVALID"


async def test_code_older_than_10_minutes_is_refused(client, outbox):
    with time_machine.travel(datetime.now(timezone.utc), tick=False) as clock:   # freeze the clock
        challenge, code = await start_login(client, outbox)
        clock.shift(timedelta(minutes=10, seconds=1))
        r = await verify(client, challenge, code)
    assert r.status_code == 400 and r.json()["error"]["code"] == "OTP_EXPIRED"


async def test_code_just_inside_10_minutes_works(client, outbox):
    with time_machine.travel(datetime.now(timezone.utc), tick=False) as clock:
        challenge, code = await start_login(client, outbox)
        clock.shift(timedelta(minutes=9, seconds=50))
        r = await verify(client, challenge, code)
    assert r.status_code == 200
