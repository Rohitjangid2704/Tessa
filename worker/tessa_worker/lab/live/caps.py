from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

IDLE_LIMIT = timedelta(minutes=5)
MIN_WAIT = timedelta(seconds=1)
REPLAY_SECONDS_PER_ACTION = 20
REPLAYS_PLANNED_FOR = 5
REPLAY_MARGIN = timedelta(minutes=2)


class CapKind(StrEnum):
    actions = "actions"
    cost = "cost"
    time = "time"


@dataclass(frozen=True, slots=True)
class Caps:
    max_actions: int
    max_cost_usd: float
    deadline_at: datetime


def reached_cap(caps: Caps, actions_used: int, cost_usd: float, now: datetime) -> CapKind | None:
    if now >= caps.deadline_at:
        return CapKind.time
    if actions_used >= caps.max_actions:
        return CapKind.actions
    if cost_usd > caps.max_cost_usd:
        return CapKind.cost
    return None


def actions_left(caps: Caps, actions_used: int) -> int:
    return max(caps.max_actions - actions_used, 0)


def idle_expired(last_activity: datetime, now: datetime) -> bool:
    return now - last_activity >= IDLE_LIMIT


def replay_timeout(step_timeout_seconds: int, actions_used: int) -> timedelta:
    per_replay = max(step_timeout_seconds, REPLAY_SECONDS_PER_ACTION * actions_used)
    return timedelta(seconds=per_replay * REPLAYS_PLANNED_FOR) + REPLAY_MARGIN


def wait_before_recheck(
    caps: Caps, last_activity: datetime, now: datetime, handlers_running: int
) -> timedelta:
    until_deadline = caps.deadline_at - now
    if handlers_running > 0:
        return max(until_deadline, MIN_WAIT)
    until_idle = last_activity + IDLE_LIMIT - now
    return max(min(until_deadline, until_idle), MIN_WAIT)
