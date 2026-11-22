import json

import pytest

from job_intelligence import fixture_repository as fixtures


@pytest.fixture
def load_fixture(tmp_path, monkeypatch):
    path = tmp_path / "jobs.json"
    monkeypatch.setattr(fixtures, "_FIXTURE_PATH", path)

    def load(records):
        path.write_text(json.dumps(records), encoding="utf-8")
        return fixtures.FixtureJobRepository()

    return load


@pytest.fixture
def fixture_repository(load_fixture):
    return load_fixture(
        [
            {
                "job_id": "JOB-001",
                "title": "Python Engineer",
                "company": "Example Software",
                "location": "Seattle, WA",
                "job_url": "https://example.com/jobs/job-001",
            },
            {
                "job_id": "JOB-002",
                "title": "Data Analyst",
                "company": "Example Analytics",
                "location": "Remote",
                "job_url": "https://example.com/jobs/job-002",
            },
        ]
    )
