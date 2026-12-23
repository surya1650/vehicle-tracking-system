from backend.throttle import SignInThrottle


def test_failures_expire_and_success_clears():
    now = [0.0]
    throttle = SignInThrottle(limit=2, window=10, clock=lambda: now[0])
    key = ("client", "user")
    throttle.fail(key)
    now[0] = 4
    throttle.fail(key)
    assert throttle.retry_after(key) == 6
    assert throttle.retry_after(("client", "other")) == 0
    now[0] = 10
    assert throttle.retry_after(key) == 0
    throttle.fail(key)
    assert throttle.retry_after(key) > 0
    throttle.clear(key)
    assert throttle.retry_after(key) == 0


def test_tracked_keys_are_bounded():
    throttle = SignInThrottle(limit=1, capacity=2, clock=lambda: 0.0)
    for name in "abc":
        throttle.fail(("client", name))
    assert len(throttle.failures) == 2
    assert throttle.retry_after(("client", "a")) == 0
