from unittest.mock import Mock

import pytest
from job_intelligence.jobs import (
    InvalidSearchLimit,
    JobRepository,
    lookup_job,
    search_jobs,
)


def test_lookup_job_trims_whitespace(job_repository, sample_jobs):
    assert lookup_job(job_repository, "  JOB-001\t") == sample_jobs[0]
    job_repository.get_by_id.assert_called_once_with("JOB-001")


@pytest.mark.parametrize("job_id", ["", " \t"])
def test_lookup_job_skips_repository_for_blank_ids(job_repository, job_id):
    assert lookup_job(job_repository, job_id) is None
    job_repository.get_by_id.assert_not_called()


@pytest.mark.parametrize("job_id", ["JOB-999", "job-001"])
def test_lookup_job_preserves_case_and_returns_none_for_missing_ids(
    job_repository, job_id
):
    assert lookup_job(job_repository, job_id) is None
    job_repository.get_by_id.assert_called_once_with(job_id)


@pytest.mark.parametrize(
    ("keywords", "location", "limit", "expected_terms", "expected_location"),
    [
        (" POSTGRES\tPYTHON ", "", 1, ("postgres", "python"), ""),
        ("DATA", " rEmOtE ", 20, ("data",), "remote"),
        ("Straße", " sEaTtLe ", 10, ("strasse",), "seattle"),
        (" \t", " \t", 10, (), ""),
    ],
)
def test_search_passes_normalized_inputs_and_returns_repository_results(
    job_repository, keywords, location, limit, expected_terms, expected_location
):
    results = search_jobs(job_repository, keywords, location, limit)
    job_repository.search.assert_called_once_with(
        expected_terms, expected_location, limit
    )
    assert results is job_repository.search.return_value


def test_search_defaults_to_ten_results(job_repository):
    search_jobs(job_repository)
    job_repository.search.assert_called_once_with((), "", 10)


@pytest.mark.parametrize("limit", [0, -1, 21, True, 1.5, 2.0, "2", None])
def test_search_rejects_invalid_limits_before_reading_repository(limit):
    repository = Mock(spec=JobRepository)
    with pytest.raises(InvalidSearchLimit, match="integer between 1 and 20"):
        search_jobs(repository, limit=limit)
    repository.search.assert_not_called()
