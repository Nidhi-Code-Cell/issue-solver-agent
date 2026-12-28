"""The sliding-window limiter behind the rate limits (TASK-023). A fake clock keeps it exact."""

import threading

import pytest

from issue_solver.api.limits import SlidingWindowLimiter


class Clock:
    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def clock() -> Clock:
    return Clock()


def limiter(clock: Clock, limit: int = 3, window: float = 60.0, **kw: int) -> SlidingWindowLimiter:
    return SlidingWindowLimiter(limit, window, clock=clock, **kw)


class TestTheWindow:
    def test_hits_up_to_the_limit_are_allowed(self, clock: Clock) -> None:
        guard = limiter(clock)
        assert [guard.hit("a") for _ in range(3)] == [None, None, None]

    def test_the_next_hit_is_refused_and_says_how_long_to_wait(self, clock: Clock) -> None:
        guard = limiter(clock)
        for _ in range(3):
            guard.hit("a")
        assert guard.hit("a") == 60

    def test_the_wait_shrinks_as_time_passes(self, clock: Clock) -> None:
        guard = limiter(clock)
        for _ in range(3):
            guard.hit("a")
        clock.advance(45)
        assert guard.hit("a") == 15

    def test_the_wait_is_never_less_than_one_second(self, clock: Clock) -> None:
        guard = limiter(clock)
        for _ in range(3):
            guard.hit("a")
        clock.advance(59.9)
        assert guard.hit("a") == 1

    def test_allowed_again_once_the_oldest_hit_leaves_the_window(self, clock: Clock) -> None:
        guard = limiter(clock)
        for _ in range(3):
            guard.hit("a")
        clock.advance(60)
        assert guard.hit("a") is None

    def test_a_refused_hit_does_not_extend_the_wait(self, clock: Clock) -> None:
        guard = limiter(clock)
        for _ in range(3):
            guard.hit("a")
        for _ in range(50):
            assert guard.hit("a") is not None
        clock.advance(60)
        assert guard.hit("a") is None  # hammering while blocked did not cost extra time

    def test_straddling_a_minute_boundary_does_not_double_the_allowance(self, clock: Clock) -> None:
        """A counter that resets every minute would allow 2x the limit across the reset."""
        guard = limiter(clock)
        clock.advance(59)
        assert [guard.hit("a") for _ in range(3)] == [None] * 3  # the end of one minute...
        clock.advance(2)
        assert guard.hit("a") is not None  # ...and the start of the next is still full

    def test_only_hits_inside_the_window_count(self, clock: Clock) -> None:
        guard = limiter(clock)
        guard.hit("a")
        guard.hit("a")
        clock.advance(61)
        assert [guard.hit("a") for _ in range(3)] == [None] * 3
        assert guard.hit("a") is not None


class TestKeys:
    def test_each_key_has_its_own_allowance(self, clock: Clock) -> None:
        guard = limiter(clock, limit=1)
        assert guard.hit("alice") is None
        assert guard.hit("alice") is not None
        assert guard.hit("bob") is None

    def test_a_key_is_matched_exactly(self, clock: Clock) -> None:
        guard = limiter(clock, limit=1)
        guard.hit("alice")
        assert guard.hit("Alice") is None
        assert guard.hit("alice ") is None
        assert guard.hit("") is None


class TestSwitchedOff:
    def test_zero_means_no_limit(self, clock: Clock) -> None:
        guard = limiter(clock, limit=0)
        assert not guard.enabled
        assert all(guard.hit("a") is None for _ in range(10_000))

    def test_an_unlimited_limiter_remembers_nothing(self, clock: Clock) -> None:
        guard = limiter(clock, limit=0)
        guard.hit("a")
        assert guard.tracked_keys() == 0


class TestMemory:
    def test_the_number_of_remembered_keys_is_bounded(self, clock: Clock) -> None:
        guard = limiter(clock, limit=5, max_keys=100)
        for number in range(5_000):
            guard.hit(f"visitor-{number}")
        assert guard.tracked_keys() <= 100

    def test_idle_keys_are_forgotten_first(self, clock: Clock) -> None:
        guard = limiter(clock, limit=1, max_keys=10)
        for number in range(10):
            guard.hit(f"old-{number}")
        clock.advance(120)
        guard.hit("fresh-a")
        guard.hit("fresh-b")
        assert guard.tracked_keys() <= 10
        assert guard.hit("fresh-a") is not None  # still being counted

    def test_a_flood_of_new_keys_cannot_wipe_a_blocked_user_clean(self, clock: Clock) -> None:
        """Someone blocked a moment ago must not be freed by others' traffic filling the table."""
        guard = limiter(clock, limit=1, max_keys=50)
        guard.hit("blocked-user")
        assert guard.hit("blocked-user") is not None
        for number in range(30):  # fewer new keys than the table holds
            guard.hit(f"other-{number}")
        assert guard.hit("blocked-user") is not None


class TestSeveralCallersAtOnce:
    def test_parallel_callers_cannot_get_past_the_limit(self, clock: Clock) -> None:
        guard = limiter(clock, limit=10)
        allowed: list[bool] = []
        gate = threading.Barrier(40)

        def worker() -> None:
            gate.wait()
            allowed.append(guard.hit("shared") is None)

        threads = [threading.Thread(target=worker) for _ in range(40)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        assert allowed.count(True) == 10
        assert allowed.count(False) == 30
