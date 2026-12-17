from datetime import UTC, datetime, timedelta

from apps.core.app.models.jobs import Job
from apps.workers.queue_worker import MAX_ATTEMPTS, _owns_claim, _release_stale_job

NOW = datetime(2026, 12, 16, 9, 0, tzinfo=UTC)


def _running_job(**overrides) -> Job:
    values = {
        "status": "running",
        "started_at": NOW - timedelta(minutes=5),
        "heartbeat_at": NOW - timedelta(minutes=4),
        "attempts": 1,
        "cancel_requested": False,
    }
    values.update(overrides)
    return Job(**values)


def test_stale_job_with_attempts_left_is_requeued_and_lease_cleared():
    job = _running_job()
    _release_stale_job(job, NOW)
    assert job.status == "queued"
    assert job.started_at is None
    assert job.heartbeat_at is None
    assert job.finished_at is None


def test_stale_job_out_of_attempts_fails():
    job = _running_job(attempts=MAX_ATTEMPTS)
    _release_stale_job(job, NOW)
    assert job.status == "failed"
    assert job.error == "worker_timeout"
    assert job.finished_at == NOW


def test_stale_job_with_cancel_request_is_cancelled_not_retried():
    job = _running_job(cancel_requested=True)
    _release_stale_job(job, NOW)
    assert job.status == "cancelled"
    assert job.finished_at == NOW


def test_worker_owns_only_its_own_running_claim():
    claimed_at = NOW - timedelta(minutes=5)
    assert _owns_claim(_running_job(started_at=claimed_at), claimed_at)
    # Recovery re-queued the job: the old worker must not write its result.
    assert not _owns_claim(_running_job(status="queued", started_at=None), claimed_at)
    # Another worker re-claimed it later.
    assert not _owns_claim(_running_job(started_at=NOW), claimed_at)
    assert not _owns_claim(None, claimed_at)
