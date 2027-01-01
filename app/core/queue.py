from saq import Queue
from saq.utils import now
from app.core.config import settings

queue = Queue.from_url(settings.REDIS_URL, name="tasks")


async def queue_counts(task_queue: Queue) -> dict[str, int]:
    """Read Redis queue counters atomically, including delayed retries."""
    async with task_queue.redis.pipeline(transaction=True) as pipeline:
        pipeline.llen(task_queue._queued)
        pipeline.llen(task_queue._active)
        pipeline.zcard(task_queue._incomplete)
        # SAQ scores worker registrations by expiration time in milliseconds.
        pipeline.zcount(task_queue._stats, now(), "+inf")
        queued, active, incomplete, workers = await pipeline.execute()
    return {
        "workers": workers,
        "queued": queued,
        "active": active,
        "scheduled": max(0, incomplete - queued - active),
    }
