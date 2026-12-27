from app.services import jobs


class FakeQueue:
    def __init__(self):
        self.kwargs = None

    def enqueue(self, *args, **kwargs):
        self.kwargs = kwargs
        return type("FakeJob", (), {"id": kwargs["job_id"]})()


def test_ingestion_job_id_uses_rq_safe_characters(monkeypatch):
    queue = FakeQueue()
    monkeypatch.setattr(jobs, "job_queue", lambda name: queue)

    job = jobs.enqueue_ingestion("doc-123", retry=True)

    assert job.id.startswith("ingest-doc-123-")
    assert ":" not in job.id
    assert queue.kwargs["retry"].max == 3
    assert queue.kwargs["retry"].intervals == [10, 30, 90]


def test_ingestion_retry_is_disabled_by_default(monkeypatch):
    queue = FakeQueue()
    monkeypatch.setattr(jobs, "job_queue", lambda name: queue)

    jobs.enqueue_ingestion("doc-456")

    assert queue.kwargs["retry"] is None


def test_evaluation_job_id_uses_rq_safe_characters(monkeypatch):
    queue = FakeQueue()
    monkeypatch.setattr(jobs, "job_queue", lambda name: queue)

    job = jobs.enqueue_evaluation("run-123")

    assert job.id == "evaluation-run-123"
    assert job.id == jobs.evaluation_job_id("run-123")
    assert ":" not in job.id


def test_evaluation_recovery_uses_same_canonical_job_id():
    assert jobs.evaluation_job_id("run-123") == "evaluation-run-123"


class FakeStartedRegistry:
    def __init__(self):
        self.cleaned = False

    def cleanup(self):
        self.cleaned = True


def test_cleanup_abandoned_jobs_runs_started_registry_cleanup(monkeypatch):
    queue = type("FakeQueue", (), {})()
    queue.started_job_registry = FakeStartedRegistry()
    monkeypatch.setattr(jobs, "job_queue", lambda name: queue)

    jobs.cleanup_abandoned_jobs("ingestion")

    assert queue.started_job_registry.cleaned is True
