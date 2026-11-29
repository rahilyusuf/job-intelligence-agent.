"""Choose the repository at agent startup."""

import os

from .fixture_repository import FixtureJobRepository
from .jobs import JobRepository


def create_job_repository() -> JobRepository:
    backend = os.getenv("JOB_REPOSITORY_BACKEND", "fixture").strip().lower()
    if backend == "fixture":
        return FixtureJobRepository()
    if backend != "bigquery":
        raise ValueError("JOB_REPOSITORY_BACKEND must be 'fixture' or 'bigquery'.")

    from .bigquery_repository import BigQueryJobRepository

    return BigQueryJobRepository(
        project=os.getenv("BQ_PROJECT_ID", ""),
        dataset=os.getenv("BQ_DATASET", ""),
        table=os.getenv("BQ_TABLE", ""),
        location=os.getenv("BQ_LOCATION", ""),
        maximum_bytes_billed=_positive_integer("BQ_MAX_BYTES_BILLED", 20 * 1024 * 1024),
        timeout_seconds=_positive_integer("BQ_QUERY_TIMEOUT_SECONDS", 10),
    )


def _positive_integer(name: str, default: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except ValueError:
        raise ValueError(f"{name} must be a positive integer.") from None
    if value < 1:
        raise ValueError(f"{name} must be a positive integer.")
    return value
