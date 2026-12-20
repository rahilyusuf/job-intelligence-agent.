from dataclasses import dataclass
from time import perf_counter_ns
from typing import ClassVar, Protocol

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

    def search(
        self, terms: tuple[str, ...], location: str, limit: int
    ) -> list[Job]: ...


class InvalidSearchLimit(ValueError):
    """The requested limit is outside the supported search range."""


class RepositoryQueryError(RuntimeError):
    """A repository failure with a message safe to return from a tool."""

    _MESSAGES: ClassVar[dict[str, str]] = {
        "repository_permission_denied": "The job catalog could not be accessed.",
        "repository_timeout": "The job catalog query timed out. Please try again.",
        "repository_query_failed": "The job catalog query could not be completed.",
    }

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(self._MESSAGES[code])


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
    validate_search_limit(limit)
    return repository.search(
        tuple(keywords.casefold().split()), location.strip().casefold(), limit
    )


def validate_search_limit(limit: int) -> None:
    if type(limit) is not int or not 1 <= limit <= _MAX_SEARCH_LIMIT:
        raise InvalidSearchLimit(
            f"limit must be an integer between 1 and {_MAX_SEARCH_LIMIT}."
        )
