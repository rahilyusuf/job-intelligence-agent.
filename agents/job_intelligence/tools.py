from collections.abc import Callable
from time import perf_counter_ns

from google.adk.tools import ToolContext

from .jobs import (
    InvalidSearchLimit,
    Job,
    JobRepository,
    RepositoryQueryError,
    lookup_job,
)
from .jobs import search_jobs as search_repository_jobs
from .logging_config import elapsed_ms, logger, safe_exception_type

SEARCH_LIMIT_REACHED = "temp:search_limit_reached"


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
        keywords: str = "",
        location: str = "",
        limit: int = 10,
        tool_context: ToolContext | None = None,
    ) -> dict[str, int | str | list[dict[str, str]]]:
        """Find jobs in the catalog by keywords and location.

        Args:
            keywords: Essential role and technology terms, separated by spaces.
                All terms must match the title or description. Omit location and
                experience requirements. Leave empty for browsing.
            location: One location substring, such as Riyadh or Remote. Leave
                empty if the user did not specify a location.
            limit: Use 20 for 'all' or any count above 20. Otherwise use the
                requested count from 1 to 20, defaulting to 10 when unspecified.

        Returns:
            Jobs in catalog order and their returned count, not a total match
            count. A result at the limit may be incomplete. Years of experience
            are not verified. Invalid limits and query failures return error_code
            and a safe error message.
        """
        tool = {"tool": "search_jobs"}
        if tool_context is not None:
            tool_context.state[SEARCH_LIMIT_REACHED] = False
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
        if tool_context is not None:
            tool_context.state[SEARCH_LIMIT_REACHED] = len(results) == limit
        return {"count": len(results), "jobs": results}

    return search_jobs
