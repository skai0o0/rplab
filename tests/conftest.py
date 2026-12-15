import pytest


@pytest.fixture(autouse=True)
def _background_jobs_run_inline(monkeypatch):
    """Commit-time embeds run on a background thread in the app. In tests they run inline, so a test's
    temp database is never deleted under a live writer (Windows refuses to delete an open file)."""
    from rplab.pipeline import v3_pipeline

    monkeypatch.setattr(v3_pipeline, "_in_background", lambda job: job())
    yield
