import asyncio
import logging
from time import perf_counter
from datetime import datetime, timezone, timedelta
from typing import Any, Dict
from sqlmodel import select

import redis.asyncio as aioredis

from app.core.config import settings
from app.core.storage import get_storage
from app.core.database import async_session_maker
from app.models.job import Job, JobStatus
from app.schemas.job import JobProgressUpdate
from app.pdf import render_pdf
from app.observability import record_attempt

logger = logging.getLogger("saq")


async def report_progress(session, job: Job, progress: int, status: JobStatus):
    """Persist a checkpoint before notifying live subscribers."""
    job.progress = progress
    job.status = status
    job.updated_at = datetime.now(timezone.utc)
    if status in (JobStatus.COMPLETED, JobStatus.FAILED):
        job.expires_at = (
            job.updated_at + timedelta(days=job.retention_days)
            if job.retention_days
            else None
        )
    else:
        job.expires_at = None
    session.add(job)
    await session.commit()

    update = JobProgressUpdate(
        job_id=job.id,
        status=job.status,
        progress=job.progress,
        updated_at=job.updated_at,
    )
    try:
        async with aioredis.from_url(
            settings.REDIS_URL, socket_connect_timeout=2, socket_timeout=2
        ) as redis_client:
            await redis_client.publish(
                f"job_progress:{job.id}", update.model_dump_json()
            )
    except Exception:
        # A notification outage must not change the persisted task outcome.
        logger.warning("Could not publish progress for job %s", job.id, exc_info=True)


async def process_pdf_render(ctx: Dict[str, Any], **kwargs: Any):
    """Background task function to process PDF rendering.

    Handles both direct kwargs (id=1, filename='foo.pdf')
    and dictionary wrapped kwargs (payload={'id': 1, 'filename': 'foo.pdf'}).
    """
    # Extract payload regardless of how SAQ unpacked kwargs
    payload = kwargs.get("payload", kwargs)
    job_id = payload.get("id")

    if not job_id:
        logger.error(f"Received job payload missing 'id': {kwargs}")
        return

    async with async_session_maker() as session:
        # 1. Fetch job and update status to PROCESSING
        job = (
            await session.exec(select(Job).where(Job.id == job_id).with_for_update())
        ).one_or_none()
        if not job:
            logger.warning(f"Job ID {job_id} not found in database.")
            return

        dispatch_key = payload.get("dispatch_key")
        if dispatch_key and dispatch_key != job.dispatch_key:
            return  # Ignore a delivery belonging to a previous requeue generation.
        if job.status in (JobStatus.COMPLETED, JobStatus.FAILED):
            return
        queued_attempt = ctx.get("job")
        # Under the row lock, retry_count counts prior attempts. PROCESSING
        # also claims the current one. A later SAQ attempt can still recover
        # a dead worker before the reconciler has changed the row to PENDING.
        claimed = job.retry_count + int(job.status == JobStatus.PROCESSING)
        if queued_attempt is not None and queued_attempt.attempts <= claimed:
            return
        if queued_attempt is None and job.status == JobStatus.PROCESSING:
            return
        # A worker receipt resolves a lost enqueue acknowledgement, even if
        # the dispatcher died before clearing its database delivery marker.
        job.dispatch_pending = False
        job.result_reserved_bytes = max(
            job.result_reserved_bytes, job.result_limit_bytes
        )

        if queued_attempt:
            # Earlier attempts may have died before incrementing PostgreSQL.
            job.retry_count = max(job.retry_count, queued_attempt.attempts - 1)

        started = perf_counter()
        outcome = "failure"
        terminal_failure = False
        try:
            await report_progress(session, job, 0, JobStatus.PROCESSING)

            try:

                async def on_progress(progress: int):
                    await report_progress(session, job, progress, JobStatus.PROCESSING)

                result_size = await render_pdf(
                    job_id, on_progress, max_result_bytes=job.result_limit_bytes
                )
                job.result_bytes = result_size
                job.result_reserved_bytes = 0
                if job.input_bytes is None:
                    job.input_bytes = await asyncio.to_thread(
                        get_storage().size, job_id, "input.pdf"
                    )

                # 3. Mark job as COMPLETED
                job.error_message = None
                await report_progress(session, job, 100, JobStatus.COMPLETED)
                outcome = "success"
                logger.info(f"Successfully processed Job ID {job_id}")

            except Exception as exc:
                # 4. Handle failure and update database state
                job.retry_count += 1
                job.status = (
                    JobStatus.FAILED
                    if job.retry_count >= job.max_retries
                    else JobStatus.PENDING
                )

                job.error_message = str(exc)
                await report_progress(session, job, job.progress, job.status)
                terminal_failure = job.status == JobStatus.FAILED
                logger.error(f"Failed processing Job ID {job_id}: {exc}")
                raise exc

        except asyncio.CancelledError:
            outcome = "cancelled"
            raise
        finally:
            await record_attempt(
                outcome,
                max(0, perf_counter() - started),
                terminal_failure,
            )
