from dataclasses import asdict, replace
from unittest.mock import Mock

import pytest
from job_intelligence.jobs import (
    InvalidSearchLimit,
    Job,
    JobRepository,
    lookup_job,
    search_jobs,
)


@pytest.fixture
def search_catalog(fixture_repository, load_fixture):
    first = fixture_repository.get_by_id("JOB-001")
    second = fixture_repository.get_by_id("JOB-002")
    first = replace(first, description="Build data pipelines with PostgreSQL.")
    return load_fixture([asdict(second), asdict(first)])


def test_lookup_job_trims_whitespace(fixture_repository):
    assert lookup_job(fixture_repository, "  JOB-001\t") == Job(
        job_id="JOB-001",
        title="Python Engineer",
        company="Example Software",
        location="Seattle, WA",
        job_url="https://example.com/jobs/job-001",
    )


@pytest.mark.parametrize("job_id", ["", " \t", "JOB-999", "job-001"])
def test_lookup_job_returns_none_for_missing_id(fixture_repository, job_id):
    assert lookup_job(fixture_repository, job_id) is None


def test_exported_fixture_fields_support_lookup_and_description_search(load_fixture):
    repository = load_fixture(
        [
            {
                "jobId": "export-001",
                "title": "Software Engineer",
                "companyName": "Example Software",
                "location": None,
                "jobUrl": "https://example.com/jobs/export-001",
                "descriptionText": "Maintain PostgreSQL data pipelines.",
                "companyDomain": "example.com",
            }
        ]
    )

    job = lookup_job(repository, "export-001")
    assert job == Job(
        job_id="export-001",
        title="Software Engineer",
        company="Example Software",
        location="",
        job_url="https://example.com/jobs/export-001",
        description="Maintain PostgreSQL data pipelines.",
    )
    assert search_jobs(repository, keywords="postgresql") == [job]
    assert search_jobs(repository, location="Remote") == []


@pytest.mark.parametrize(
    ("keywords", "location", "expected_ids"),
    [
        ("pYtHoN", "", ["JOB-001"]),
        ("POSTGRES", "", ["JOB-001"]),
        (" POSTGRES\tPYTHON ", "", ["JOB-001"]),
        ("python kubernetes", "", []),
        ("data", "", ["JOB-001", "JOB-002"]),
        ("", " sEaTtLe ", ["JOB-001"]),
        ("DATA", "rEmOtE", ["JOB-002"]),
        ("python", "Remote", []),
        (" \t", " \t", ["JOB-001", "JOB-002"]),
    ],
)
def test_search_filters(search_catalog, keywords, location, expected_ids):
    results = search_jobs(search_catalog, keywords=keywords, location=location)
    assert [job.job_id for job in results] == expected_ids


def test_search_sorts_before_applying_limits(fixture_repository, load_fixture):
    job = fixture_repository.get_by_id("JOB-001")
    repository = load_fixture(
        [asdict(replace(job, job_id=f"JOB-{index:03}")) for index in range(25, 0, -1)]
    )

    for limit in (1, 10, 20):
        results = search_jobs(repository, limit=limit)
        assert [item.job_id for item in results] == [
            f"JOB-{index:03}" for index in range(1, limit + 1)
        ]
    assert search_jobs(repository) == search_jobs(repository, limit=10)


@pytest.mark.parametrize("limit", [0, -1, 21, True, 1.5, 2.0, "2", None])
def test_search_rejects_invalid_limits_before_reading_repository(limit):
    repository = Mock(spec=JobRepository)
    with pytest.raises(InvalidSearchLimit, match="integer between 1 and 20"):
        search_jobs(repository, limit=limit)
    repository.search.assert_not_called()
