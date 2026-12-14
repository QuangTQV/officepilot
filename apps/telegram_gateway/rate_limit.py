import time
from collections import defaultdict, deque

RATE_LIMIT = 20
RATE_WINDOW_SECONDS = 60
MESSAGE_TIMESTAMPS: dict[tuple[str, int], deque[float]] = defaultdict(deque)


def allow_message(platform: str, user_id: int) -> bool:
    now = time.monotonic()
    timestamps = MESSAGE_TIMESTAMPS[(platform, user_id)]
    while timestamps and now - timestamps[0] >= RATE_WINDOW_SECONDS:
        timestamps.popleft()
    if len(timestamps) >= RATE_LIMIT:
        return False
    timestamps.append(now)
    return True
