import json
import logging
from dataclasses import asdict
from datetime import datetime, timedelta

import pytest
from job_intelligence.jobs import Job
from job_intelligence.logging_config import configure_logging, logger
from job_intelligence.tools import build_get_job_tool, build_search_jobs_tool

_SENSITIVE_JOB = Job(
    job_id="private-job-id",
    title="private-title",
    company="private-company",
    location="private-location",
    job_url="https://example.com/private-url",
    description="private-description",
)
_LEVEL_NAMES = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")


@pytest.fixture(autouse=True)
def isolate_logging(monkeypatch):
    original_level = logger.level
    monkeypatch.setattr(logger, "handlers", [])
    monkeypatch.setattr(logger, "propagate", True)
    for name in ("APP_ENV", "LOG_LEVEL", "LOG_FORMAT"):
        monkeypatch.delenv(name, raising=False)
    yield
    for handler in logger.handlers[:]:
        if handler.name == "job-intelligence-application":
            logger.removeHandler(handler)
            handler.close()
    logger.setLevel(original_level)


@pytest.mark.parametrize("level", _LEVEL_NAMES)
def test_log_level_filters_all_severities(monkeypatch, capsys, level):
    monkeypatch.setenv("LOG_LEVEL", level.lower())
    monkeypatch.setenv("LOG_FORMAT", "json")
    configure_logging()

    for name in _LEVEL_NAMES:
        logger.log(getattr(logging, name), "test.event")

    records = [json.loads(line) for line in capsys.readouterr().err.splitlines()]
    assert [record["severity"] for record in records] == list(
        _LEVEL_NAMES[_LEVEL_NAMES.index(level) :]
    )


@pytest.mark.parametrize(
    ("environment", "log_format", "is_json"),
    [
        ("development", None, False),
        ("production", None, True),
        ("production", "console", False),
        ("development", "JSON", True),
        ("production", "private-invalid-format", True),
    ],
)
def test_output_formats(monkeypatch, capsys, environment, log_format, is_json):
    monkeypatch.setenv("APP_ENV", environment)
    monkeypatch.setenv("LOG_LEVEL", "private-invalid-level")
    if log_format is not None:
        monkeypatch.setenv("LOG_FORMAT", log_format)
    configure_logging()

    logger.debug("filtered.event")
    logger.info(
        "tool.completed",
        extra={
            "tool": "get_job",
            "status": "success",
            "outcome": "found",
            "duration_ms": 1.25,
        },
    )

    (line,) = capsys.readouterr().err.splitlines()
    if is_json:
        record = json.loads(line)
        timestamp = record.pop("timestamp")
        assert record == {
            "severity": "INFO",
            "service": "job-intelligence-agent",
            "event": "tool.completed",
            "tool": "get_job",
            "status": "success",
            "outcome": "found",
            "duration_ms": 1.25,
        }
    else:
        timestamp, message = line.split(" ", 1)
        assert message == (
            "INFO job-intelligence-agent tool.completed tool=get_job "
            "status=success outcome=found duration_ms=1.25"
        )
    assert datetime.fromisoformat(timestamp).utcoffset() == timedelta(0)


def test_setup_keeps_one_handler_and_leaves_framework_handlers_intact(capsys):
    framework_loggers = [
        logging.getLogger(name) for name in (None, "uvicorn", "google_adk")
    ]
    before = [(item.handlers[:], item.level) for item in framework_loggers]
    existing_handlers = logger.handlers[:]
    configure_logging()
    handlers = logger.handlers[:]
    configure_logging()

    assert len(handlers) == len(existing_handlers) + 1
    assert logger.handlers == handlers
    assert not logger.propagate
    assert [(item.handlers, item.level) for item in framework_loggers] == before
    logger.info("test.event")
    assert capsys.readouterr().err.count("test.event") == 1


@pytest.mark.parametrize(
    ("job_id", "job", "repository_called"),
    [
        (_SENSITIVE_JOB.job_id, _SENSITIVE_JOB, True),
        ("private-missing-id", None, True),
        (" \t", None, False),
    ],
)
def test_lookup_events_and_response(
    monkeypatch, capsys, job_id, job, repository_called
):
    class Repository:
        def get_by_id(self, requested_id):
            calls.append(requested_id)
            return job

    monkeypatch.setenv("LOG_LEVEL", "DEBUG")
    monkeypatch.setenv("LOG_FORMAT", "json")
    configure_logging()

    calls = []
    expected_job = None
    if job is not None:
        expected_job = asdict(job)
        del expected_job["description"]
    assert build_get_job_tool(Repository())(job_id) == {"job": expected_job}
    assert calls == ([job_id] if repository_called else [])
    output = capsys.readouterr().err
    records = [json.loads(line) for line in output.splitlines()]
    events = [("tool.started", "INFO")]
    if repository_called:
        events.extend(
            [
                ("repository.lookup.started", "DEBUG"),
                ("repository.lookup.completed", "DEBUG"),
            ]
        )
        assert records[2]["status"] == "success"
        assert records[2]["duration_ms"] >= 0
    events.extend(
        [("job.found" if job else "job.not_found", "INFO"), ("tool.completed", "INFO")]
    )
    assert [(record["event"], record["severity"]) for record in records] == events
    assert records[-1]["status"] == "success"
    assert records[-1]["outcome"] == ("found" if job else "not_found")
    assert records[-1]["duration_ms"] >= 0
    assert "private-" not in output


@pytest.mark.parametrize(
    ("error_type", "expected_type"),
    [
        (RuntimeError, "RuntimeError"),
        (type("PrivateException", (Exception,), {}), "Exception"),
    ],
)
def test_failure_is_sanitized_and_reraised(
    monkeypatch, capsys, error_type, expected_type
):
    class Repository:
        def get_by_id(self, job_id):
            raise error

    monkeypatch.setenv("LOG_LEVEL", "DEBUG")
    monkeypatch.setenv("LOG_FORMAT", "json")
    configure_logging()

    error = error_type("private-credential")
    with pytest.raises(error_type) as caught:
        build_get_job_tool(Repository())("private-job-id")

    assert caught.value is error
    output = capsys.readouterr().err
    records = [json.loads(line) for line in output.splitlines()]
    assert [record["event"] for record in records] == [
        "tool.started",
        "repository.lookup.started",
        "repository.lookup.completed",
        "tool.failed",
    ]
    assert records[2]["status"] == "failed"
    assert records[2]["duration_ms"] >= 0
    assert records[-1]["severity"] == "ERROR"
    assert records[-1]["status"] == "failed"
    assert "outcome" not in records[-1]
    assert records[-1]["exception_type"] == expected_type
    assert records[-1]["error_code"] == "get_job_failed"
    assert records[-1]["duration_ms"] >= 0
    assert "private-" not in output
    assert "PrivateException" not in output
    assert "Traceback" not in output


@pytest.mark.parametrize(
    ("keywords", "limit", "outcome", "severity"),
    [
        ("private-description", 1, "found", "INFO"),
        ("private-missing-term", 1, "no_matches", "INFO"),
        ("private-description", 21, "invalid_limit", "WARNING"),
    ],
)
def test_search_logs_sanitized_outcome(
    monkeypatch, capsys, job_repository, keywords, limit, outcome, severity
):
    job_repository.search.return_value = [_SENSITIVE_JOB] if outcome == "found" else []
    monkeypatch.setenv("LOG_FORMAT", "json")
    configure_logging()

    result = build_search_jobs_tool(job_repository)(keywords, "private-location", limit)
    output = capsys.readouterr().err
    started, terminal = [json.loads(line) for line in output.splitlines()]
    assert started["event"] == "tool.started"
    assert started["tool"] == terminal["tool"] == "search_jobs"
    assert terminal["severity"] == severity
    assert terminal["outcome"] == outcome
    assert terminal["duration_ms"] >= 0
    if outcome == "invalid_limit":
        assert terminal["event"] == "tool.failed"
        assert terminal["status"] == "failed"
        assert terminal["error_code"] == result["error_code"] == "invalid_limit"
    else:
        assert terminal["event"] == "tool.completed"
        assert terminal["status"] == "success"
        if outcome == "found":
            assert result["count"] == 1
            assert "description" not in result["jobs"][0]
        else:
            assert result == {"count": 0, "jobs": []}
    assert "private-" not in output


def test_search_logs_repository_failure_and_reraises(monkeypatch, capsys):
    class Repository:
        def search(self, terms, location, limit):
            raise error

    monkeypatch.setenv("LOG_FORMAT", "json")
    configure_logging()

    error = RuntimeError("private-credential")
    with pytest.raises(RuntimeError) as caught:
        build_search_jobs_tool(Repository())("private-keyword", "private-location")

    assert caught.value is error
    output = capsys.readouterr().err
    started, failed = [json.loads(line) for line in output.splitlines()]
    assert started["event"] == "tool.started"
    assert failed["event"] == "tool.failed"
    assert failed["tool"] == "search_jobs"
    assert failed["severity"] == "ERROR"
    assert failed["status"] == "failed"
    assert failed["outcome"] == "error"
    assert failed["error_code"] == "search_jobs_failed"
    assert failed["exception_type"] == "RuntimeError"
    assert failed["duration_ms"] >= 0
    assert "private-" not in output
