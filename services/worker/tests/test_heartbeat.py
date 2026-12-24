from stepsolve_worker.heartbeat import HEARTBEAT_INTERVAL_S, HEARTBEAT_TTL_S, beat, heartbeat_key


class FakeStore:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, int]] = []

    def set(self, name: str, value: str, ex: int) -> None:
        self.calls.append((name, value, ex))


def test_beat_writes_key_with_ttl() -> None:
    store = FakeStore()
    beat(store, "w1", 12.5)
    assert store.calls == [(heartbeat_key("w1"), "12.500", HEARTBEAT_TTL_S)]


def test_ttl_survives_missed_beats() -> None:
    # A worker that misses one beat (slow GC, brief Redis hiccup) must still count as alive.
    assert HEARTBEAT_TTL_S >= 2 * HEARTBEAT_INTERVAL_S
