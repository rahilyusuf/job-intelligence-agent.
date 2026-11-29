"""Configure the BigQuery repository at agent startup."""

import os

from .bigquery_repository import BigQueryJobRepository
from .jobs import JobRepository, RepositoryQueryError


def create_job_repository() -> JobRepository:
    try:
        return BigQueryJobRepository(
            project=os.getenv("BQ_PROJECT_ID", ""),
            dataset=os.getenv("BQ_DATASET", ""),
            table=os.getenv("BQ_TABLE", ""),
            location=os.getenv("BQ_LOCATION", ""),
            maximum_bytes_billed=_positive_integer(
                "BQ_MAX_BYTES_BILLED", 20 * 1024 * 1024
            ),
            timeout_seconds=_positive_integer("BQ_QUERY_TIMEOUT_SECONDS", 10),
        )
    except RepositoryQueryError as error:
        if error.code == "repository_permission_denied":
            raise RuntimeError(
                "BigQuery credentials are unavailable. Configure Application Default "
                "Credentials before starting the agent."
            ) from None
        raise RuntimeError(
            f"BigQuery repository initialization failed. {error}"
        ) from None


def _positive_integer(name: str, default: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except ValueError:
        raise ValueError(f"{name} must be a positive integer.") from None
    if value < 1:
        raise ValueError(f"{name} must be a positive integer.")
    return value
