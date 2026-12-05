from datetime import UTC, datetime, timedelta

from tessa_worker.lab.live.caps import (
    IDLE_LIMIT,
    MIN_WAIT,
    CapKind,
    Caps,
    actions_left,
    idle_expired,
    reached_cap,
    replay_timeout,
    wait_before_recheck,
)

START = datetime(2026, 11, 18, 9, 0, tzinfo=UTC)
CAPS = Caps(max_actions=3, max_cost_usd=1.0, deadline_at=START + timedelta(minutes=10))


def test_no_cap_is_reached_at_the_start() -> None:
    assert reached_cap(CAPS, 0, 0.0, START) is None


def test_the_action_cap_is_reached_after_the_last_allowed_action() -> None:
    assert reached_cap(CAPS, 2, 0.0, START) is None
    assert reached_cap(CAPS, 3, 0.0, START) is CapKind.actions


def test_the_cost_cap_is_exceeded_only_above_the_limit() -> None:
    assert reached_cap(CAPS, 0, 1.0, START) is None
    assert reached_cap(CAPS, 0, 1.01, START) is CapKind.cost


def test_the_deadline_wins_over_the_other_caps() -> None:
    assert reached_cap(CAPS, 3, 2.0, CAPS.deadline_at) is CapKind.time
    assert reached_cap(CAPS, 0, 0.0, CAPS.deadline_at - timedelta(seconds=1)) is None


def test_actions_left_counts_down_and_stops_at_zero() -> None:
    assert actions_left(CAPS, 0) == 3
    assert actions_left(CAPS, 2) == 1
    assert actions_left(CAPS, 7) == 0


def test_a_session_is_idle_after_five_minutes_without_an_update() -> None:
    assert timedelta(minutes=5) == IDLE_LIMIT
    assert not idle_expired(START, START + timedelta(minutes=4, seconds=59))
    assert idle_expired(START, START + timedelta(minutes=5))


def test_the_wait_ends_at_the_nearer_of_idle_expiry_and_deadline() -> None:
    now = START + timedelta(minutes=1)
    assert wait_before_recheck(CAPS, START, now, 0) == timedelta(minutes=4)
    late = START + timedelta(minutes=8)
    assert wait_before_recheck(CAPS, late, late, 0) == timedelta(minutes=2)


def test_a_running_update_is_not_cut_short_by_the_idle_limit() -> None:
    now = START + timedelta(minutes=9)
    assert wait_before_recheck(CAPS, START, now, 1) == timedelta(minutes=1)


def test_the_wait_never_drops_below_the_minimum() -> None:
    almost = CAPS.deadline_at - timedelta(milliseconds=200)
    assert wait_before_recheck(CAPS, almost, almost, 0) == MIN_WAIT
    assert wait_before_recheck(CAPS, START, CAPS.deadline_at + timedelta(minutes=1), 1) == MIN_WAIT


def test_the_replay_time_limit_follows_the_number_of_actions() -> None:
    short = replay_timeout(60, 2)
    long = replay_timeout(60, 40)
    assert short < long
    assert long >= timedelta(seconds=20 * 40)
