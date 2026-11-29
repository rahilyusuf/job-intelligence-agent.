from collections.abc import Callable
from time import perf_counter_ns

from .jobs import (
    InvalidSearchLimit,
    Job,
    JobRepository,
    RepositoryQueryError,
    lookup_job,
)
from .jobs import search_jobs as search_repository_jobs
from .logging_config import elapsed_ms, logger, safe_exception_type


def _job_result(job: Job) -> dict[str, str]:
    return {
        "job_id": job.job_id,
        "title": job.title,
        "company": job.company,
        "location": job.location,
        "job_url": job.job_url,
    }


def build_get_job_tool(
    repository: JobRepository,
) -> Callable[[str], dict[str, dict[str, str] | str | None]]:
    def get_job(job_id: str) -> dict[str, dict[str, str] | str | None]:
        """Look up a job by its case-sensitive ID.

        Args:
            job_id: The exact job ID to look up.

        Returns:
            A job record with its URL, or a null job if no record matches.
        """
        tool = {"tool": "get_job"}
        start_ns = perf_counter_ns()
        logger.info("tool.started", extra=tool)
        try:
            job = lookup_job(repository, job_id)
            result = {"job": _job_result(job) if job is not None else None}
        except RepositoryQueryError as error:
            return {"error_code": error.code, "error": str(error)}
        except Exception as error:
            logger.error(
                "tool.failed",
                extra={
                    **tool,
                    "status": "failed",
                    "duration_ms": elapsed_ms(start_ns),
                    "error_code": "get_job_failed",
                    "exception_type": safe_exception_type(error),
                },
            )
            raise

        outcome = "found" if job is not None else "not_found"
        logger.info(f"job.{outcome}", extra=tool)
        logger.info(
            "tool.completed",
            extra={
                **tool,
                "status": "success",
                "outcome": outcome,
                "duration_ms": elapsed_ms(start_ns),
            },
        )
        return result

    return get_job


def build_search_jobs_tool(
    repository: JobRepository,
) -> Callable[..., dict[str, int | str | list[dict[str, str]]]]:
    def search_jobs(
        keywords: str = "", location: str = "", limit: int = 10
    ) -> dict[str, int | str | list[dict[str, str]]]:
        """Find jobs in the catalog by keywords and location.

        Args:
            keywords: Space-separated terms. Each must appear in the title or description.
            location: Optional location substring, such as Seattle or Remote.
            limit: Maximum number of results, from 1 to 20.

        Returns:
            The jobs and their returned count, or an error for an invalid limit.
        """
        tool = {"tool": "search_jobs"}
        start_ns = perf_counter_ns()
        logger.info("tool.started", extra=tool)
        try:
            jobs = search_repository_jobs(repository, keywords, location, limit)
            results = [_job_result(job) for job in jobs]
        except InvalidSearchLimit as error:
            logger.warning(
                "tool.failed",
                extra={
                    **tool,
                    "status": "failed",
                    "outcome": "invalid_limit",
                    "duration_ms": elapsed_ms(start_ns),
                    "error_code": "invalid_limit",
                },
            )
            return {"error_code": "invalid_limit", "error": str(error)}
        except RepositoryQueryError as error:
            return {"error_code": error.code, "error": str(error)}
        except Exception as error:
            logger.error(
                "tool.failed",
                extra={
                    **tool,
                    "status": "failed",
                    "outcome": "error",
                    "duration_ms": elapsed_ms(start_ns),
                    "error_code": "search_jobs_failed",
                    "exception_type": safe_exception_type(error),
                },
            )
            raise

        logger.info(
            "tool.completed",
            extra={
                **tool,
                "status": "success",
                "outcome": "found" if results else "no_matches",
                "duration_ms": elapsed_ms(start_ns),
            },
        )
        return {"count": len(results), "jobs": results}

    return search_jobs
