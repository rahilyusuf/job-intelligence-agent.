from unittest.mock import Mock

import pytest
from job_intelligence.jobs import Job, JobRepository


@pytest.fixture
def sample_jobs():
    return (
        Job(
            job_id="JOB-001",
            title="Python Engineer",
            company="Example Software",
            location="Seattle, WA",
            job_url="https://example.com/jobs/job-001",
        ),
        Job(
            job_id="JOB-002",
            title="Data Analyst",
            company="Example Analytics",
            location="Remote",
            job_url="https://example.com/jobs/job-002",
        ),
    )


@pytest.fixture
def job_repository(sample_jobs):
    repository = Mock(spec=JobRepository)
    repository.get_by_id.side_effect = {job.job_id: job for job in sample_jobs}.get
    repository.search.return_value = list(sample_jobs)
    return repository
