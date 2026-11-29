from collections.abc import Iterable
from dataclasses import dataclass
from time import perf_counter_ns
from typing import Protocol

from .logging_config import elapsed_ms, logger

_MAX_SEARCH_LIMIT = 20


@dataclass(frozen=True)
class Job:
    job_id: str
    title: str
    company: str
    location: str
    job_url: str
    description: str | None = None


class JobRepository(Protocol):
    def get_by_id(self, job_id: str) -> Job | None: ...

    def list_jobs(self) -> Iterable[Job]: ...


class InvalidSearchLimit(ValueError):
    """The requested limit is outside the supported search range."""


def lookup_job(repository: JobRepository, job_id: str) -> Job | None:
    job_id = job_id.strip()
    if not job_id:
        return None

    logger.debug("repository.lookup.started")
    start_ns = perf_counter_ns()
    status = "failed"
    try:
        job = repository.get_by_id(job_id)
        status = "success"
        return job
    finally:
        logger.debug(
            "repository.lookup.completed",
            extra={"status": status, "duration_ms": elapsed_ms(start_ns)},
        )


def search_jobs(
    repository: JobRepository, keywords: str = "", location: str = "", limit: int = 10
) -> list[Job]:
    if type(limit) is not int or not 1 <= limit <= _MAX_SEARCH_LIMIT:
        raise InvalidSearchLimit(
            f"limit must be an integer between 1 and {_MAX_SEARCH_LIMIT}."
        )

    terms = keywords.casefold().split()
    location_filter = location.strip().casefold()
    matches = []
    for job in repository.list_jobs():
        if location_filter not in job.location.casefold():
            continue
        title = job.title.casefold()
        description = (job.description or "").casefold()
        if all(term in title or term in description for term in terms):
            matches.append(job)
    return sorted(matches, key=lambda job: job.job_id)[:limit]
