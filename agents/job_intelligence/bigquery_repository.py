"""Read-only queries against the Harvester job catalog."""

import re
from time import perf_counter_ns

from google.api_core import exceptions as api_errors
from google.auth.exceptions import (
    DefaultCredentialsError,
    GoogleAuthError,
    RefreshError,
    TransportError,
)
from google.cloud import bigquery
from requests.exceptions import Timeout as RequestTimeout

from .jobs import Job, RepositoryQueryError, validate_search_limit
from .logging_config import elapsed_ms, logger, safe_exception_type

_SEARCHABLE_STATUSES = (
    "NEW_RAW",
    "EMBEDDING_QUEUED",
    "EMBEDDING_DONE",
    "SCORED",
    "TIER2_PENDING",
    "COMPLETE",
    "SKIPPED",
)
_JOB_FIELDS = "job_id, title, company, COALESCE(location, '') AS location, job_url"
_VERSION_ORDER = (
    "scraped_at DESC, title, company, COALESCE(location, ''), job_url, status"
)
_LOCATION_FILTER = """(
    @location = '' OR STRPOS(NORMALIZE_AND_CASEFOLD(location, NFC),
                             NORMALIZE_AND_CASEFOLD(@location, NFC)) > 0
)"""
_KEYWORD_FILTER = """
    AND NOT EXISTS (
        SELECT 1 FROM UNNEST(@terms) AS term
        WHERE STRPOS(NORMALIZE_AND_CASEFOLD(title, NFC),
                     NORMALIZE_AND_CASEFOLD(term, NFC)) = 0
          AND STRPOS(NORMALIZE_AND_CASEFOLD(COALESCE(description, ''), NFC),
                     NORMALIZE_AND_CASEFOLD(term, NFC)) = 0
    )"""
_SAFE_CLIENT_ERRORS = (
    api_errors.BadRequest,
    api_errors.DeadlineExceeded,
    api_errors.Forbidden,
    api_errors.NotFound,
    api_errors.Unauthorized,
    DefaultCredentialsError,
    RefreshError,
    TransportError,
    RequestTimeout,
)


class BigQueryJobRepository:
    def __init__(
        self,
        *,
        project: str,
        dataset: str,
        table: str,
        location: str,
        maximum_bytes_billed: int,
        timeout_seconds: int,
        client: bigquery.Client | None = None,
    ) -> None:
        _validate_identifier("BQ_PROJECT_ID", project, r"[a-z][a-z0-9-]{4,28}[a-z0-9]")
        _validate_identifier("BQ_DATASET", dataset, r"[A-Za-z0-9_]{1,1024}")
        _validate_identifier("BQ_TABLE", table, r"[A-Za-z0-9_]{1,1024}")
        _validate_identifier("BQ_LOCATION", location, r"[A-Za-z][A-Za-z0-9-]{0,63}")
        if not 1 <= maximum_bytes_billed < 2**63:
            raise ValueError("BQ_MAX_BYTES_BILLED must be a positive 64-bit integer.")
        if not 1 <= timeout_seconds <= 48 * 60 * 60:
            raise ValueError("BQ_QUERY_TIMEOUT_SECONDS must be between 1 and 172800.")
        self._table = f"`{project}.{dataset}.{table}`"
        self._location = location
        self._maximum_bytes_billed = maximum_bytes_billed
        self._timeout_seconds = timeout_seconds
        try:
            self._client = (
                client if client is not None else bigquery.Client(project=project)
            )
        except (GoogleAuthError, api_errors.GoogleAPICallError, OSError) as error:
            raise RepositoryQueryError(_query_error_code(error)) from None

    def get_by_id(self, job_id: str) -> Job | None:
        sql = f"""
            SELECT job_id, title, company, location, job_url, description
            FROM (
                SELECT {_JOB_FIELDS}, description, status
                FROM {self._table}
                WHERE job_id = @job_id
                ORDER BY {_VERSION_ORDER}, description
                LIMIT 1
            )
            WHERE status IN UNNEST(@statuses)
        """
        matches = self._query(
            "lookup",
            sql,
            [bigquery.ScalarQueryParameter("job_id", "STRING", job_id)],
            1,
        )
        return matches[0] if matches else None

    def search(self, terms: tuple[str, ...], location: str, limit: int) -> list[Job]:
        validate_search_limit(limit)
        parameters = [
            bigquery.ScalarQueryParameter("location", "STRING", location),
            bigquery.ScalarQueryParameter("limit", "INT64", limit),
        ]
        description_field = ", description" if terms else ""
        keyword_filter = _KEYWORD_FILTER if terms else ""
        if terms:
            parameters.append(bigquery.ArrayQueryParameter("terms", "STRING", terms))

        sql = f"""
            WITH latest AS (
                SELECT {_JOB_FIELDS}, status{description_field}
                FROM {self._table}
                QUALIFY ROW_NUMBER() OVER (
                    PARTITION BY job_id ORDER BY {_VERSION_ORDER}{description_field}
                ) = 1
            )
            SELECT job_id, title, company, location, job_url
            FROM latest
            WHERE status IN UNNEST(@statuses) AND {_LOCATION_FILTER}{keyword_filter}
            ORDER BY job_id
            LIMIT @limit
        """
        return self._query("search", sql, parameters, limit)

    def _query(
        self,
        operation: str,
        sql: str,
        parameters: list[bigquery.ScalarQueryParameter | bigquery.ArrayQueryParameter],
        limit: int,
    ) -> list[Job]:
        config = bigquery.QueryJobConfig(
            use_legacy_sql=False,
            query_parameters=[
                bigquery.ArrayQueryParameter(
                    "statuses", "STRING", _SEARCHABLE_STATUSES
                ),
                *parameters,
            ],
            maximum_bytes_billed=self._maximum_bytes_billed,
            job_timeout_ms=self._timeout_seconds * 1000,
        )
        logger.debug(
            "repository.query.started",
            extra={"operation": operation, "status": "started"},
        )
        start_ns = perf_counter_ns()
        try:
            query_job = self._client.query(
                sql,
                job_config=config,
                location=self._location,
                timeout=self._timeout_seconds,
                retry=None,
                job_retry=None,
            )
            remaining = self._timeout_seconds - elapsed_ms(start_ns) / 1000
            if remaining <= 0:
                raise TimeoutError
            rows = query_job.result(
                timeout=remaining, max_results=limit, retry=None, job_retry=None
            )
            jobs = [_map_job(row) for row in rows]
        except (
            api_errors.GoogleAPIError,
            GoogleAuthError,
            OSError,
            KeyError,
            TypeError,
            ValueError,
            RuntimeError,
        ) as error:
            error_code = _query_error_code(error)
            logger.error(
                "repository.query.failed",
                extra={
                    "operation": operation,
                    "status": "failed",
                    "outcome": "error",
                    "duration_ms": elapsed_ms(start_ns),
                    "error_code": error_code,
                    "exception_type": _client_exception_type(error),
                },
            )
            raise RepositoryQueryError(error_code) from None

        logger.info(
            "repository.query.completed",
            extra={
                "operation": operation,
                "status": "success",
                "outcome": "found" if jobs else "no_matches",
                "duration_ms": elapsed_ms(start_ns),
                "row_count": len(jobs),
            },
        )
        return jobs


def _validate_identifier(name: str, value: str, pattern: str) -> None:
    if not re.fullmatch(pattern, value):
        raise ValueError(f"{name} is required and must be a valid BigQuery identifier.")


def _map_job(row: bigquery.Row) -> Job:
    return Job(
        job_id=row["job_id"],
        title=row["title"],
        company=row["company"],
        location=row["location"] or "",
        job_url=row["job_url"] or "",
        description=row.get("description"),
    )


def _query_error_code(error: Exception) -> str:
    timeout_types = (TimeoutError, api_errors.DeadlineExceeded, RequestTimeout)
    if isinstance(error, timeout_types):
        return "repository_timeout"
    if isinstance(error, TransportError):
        if isinstance(error.__cause__, timeout_types):
            return "repository_timeout"
        return "repository_query_failed"
    if isinstance(
        error,
        (api_errors.Unauthorized, GoogleAuthError, PermissionError, FileNotFoundError),
    ):
        return "repository_permission_denied"

    if isinstance(error, api_errors.GoogleAPICallError):
        reasons, stopped_for_timeout = _query_error_details(error)
        if stopped_for_timeout or reasons & {"timeout", "jobTimeout"}:
            return "repository_timeout"
        if isinstance(error, api_errors.Forbidden) and (
            not reasons or "accessDenied" in reasons
        ):
            return "repository_permission_denied"
    return "repository_query_failed"


def _query_error_details(error: api_errors.GoogleAPICallError) -> tuple[set[str], bool]:
    reasons: set[str] = set()
    try:
        details = error.errors
        if isinstance(details, (list, tuple)):
            reasons = {
                reason
                for item in details
                if isinstance(item, dict)
                and type(reason := item.get("reason")) is str
                and reason.strip()
            }
        message = getattr(error, "message", None) if "stopped" in reasons else None
        return reasons, type(message) is str and "timed out" in message.lower()
    except Exception:  # noqa: BLE001 - SDK metadata must never mask the query failure.
        return reasons, False


def _client_exception_type(error: Exception) -> str:
    for error_type in _SAFE_CLIENT_ERRORS:
        if type(error) is error_type:
            return error_type.__name__
    return safe_exception_type(error)
