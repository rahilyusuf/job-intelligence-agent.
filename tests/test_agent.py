import asyncio
import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from google.adk.agents.invocation_context import InvocationContext
from google.adk.cli.utils.agent_loader import AgentLoader
from google.adk.sessions import InMemorySessionService, Session
from google.adk.tools import FunctionTool, ToolContext
from job_intelligence.jobs import JobRepository
from job_intelligence.tools import build_get_job_tool, build_search_jobs_tool


@pytest.fixture(scope="module")
def root_agent():
    repository = Mock(spec=JobRepository)
    repository.get_by_id.return_value = None
    repository.search.return_value = []
    factory = Mock(return_value=repository)
    agents_dir = Path(__file__).resolve().parents[1] / "agents"
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("ADK_DISABLE_LOAD_DOTENV", "1")
        patch.setattr("job_intelligence.repository.create_job_repository", factory)
        agent = AgentLoader(agents_dir=str(agents_dir)).load_agent("job_intelligence")
    factory.assert_called_once_with()
    return agent


def test_agent_registers_get_job_and_search_jobs(root_agent):
    assert root_agent.name == "job_intelligence"
    assert [tool.__name__ for tool in root_agent.tools] == ["get_job", "search_jobs"]
    get_job, search_jobs = root_agent.tools
    assert get_job("JOB-999") == {"job": None}
    assert search_jobs() == {"count": 0, "jobs": []}


@pytest.mark.parametrize(
    ("job_id", "expected"),
    [
        (
            "JOB-001",
            {
                "job_id": "JOB-001",
                "title": "Python Engineer",
                "company": "Example Software",
                "location": "Seattle, WA",
                "job_url": "https://example.com/jobs/job-001",
            },
        ),
        ("JOB-999", None),
        (" ", None),
    ],
)
def test_get_job_tool_returns_json(job_repository, job_id, expected):
    get_job = build_get_job_tool(job_repository)
    result = get_job(job_id)
    assert json.loads(json.dumps(result)) == {"job": expected}


@pytest.fixture
def tool_context(root_agent):
    return ToolContext(
        InvocationContext(
            agent=root_agent,
            invocation_id="offline-test",
            session=Session(id="offline", app_name=root_agent.name, user_id="test"),
            session_service=InMemorySessionService(),
        )
    )


def test_adk_function_tool_preserves_lookup_contract(job_repository, tool_context):
    get_job = build_get_job_tool(job_repository)
    tool = FunctionTool(get_job)
    declaration = tool._get_declaration()
    assert declaration.name == "get_job"
    schema = declaration.parameters_json_schema
    assert schema["required"] == ["job_id"]
    assert list(schema["properties"]) == ["job_id"]

    result = asyncio.run(
        tool.run_async(args={"job_id": "JOB-001"}, tool_context=tool_context)
    )
    assert result == get_job("JOB-001")


def test_adk_function_tool_search_contract(job_repository, sample_jobs, tool_context):
    search_jobs = build_search_jobs_tool(job_repository)
    tool = FunctionTool(search_jobs)
    declaration = tool._get_declaration()
    assert declaration.name == "search_jobs"
    schema = declaration.parameters_json_schema
    assert not schema.get("required")
    assert {
        name: (details["type"], details["default"])
        for name, details in schema["properties"].items()
    } == {
        "keywords": ("string", ""),
        "location": ("string", ""),
        "limit": ("integer", 10),
    }

    job_repository.search.return_value = [sample_jobs[1]]
    result = asyncio.run(
        tool.run_async(
            args={"keywords": "analyst", "location": "REMOTE"},
            tool_context=tool_context,
        )
    )
    assert json.loads(json.dumps(result)) == {
        "count": 1,
        "jobs": [
            {
                "job_id": "JOB-002",
                "title": "Data Analyst",
                "company": "Example Analytics",
                "location": "Remote",
                "job_url": "https://example.com/jobs/job-002",
            }
        ],
    }
    job_repository.search.assert_called_once_with(("analyst",), "remote", 10)
    job_repository.search.return_value = list(sample_jobs)
    assert asyncio.run(tool.run_async(args={}, tool_context=tool_context))["count"] == 2


def test_adk_search_returns_validation_error(job_repository, tool_context):
    search_jobs = build_search_jobs_tool(job_repository)
    result = asyncio.run(
        FunctionTool(search_jobs).run_async(
            args={"limit": 21}, tool_context=tool_context
        )
    )
    assert result == {
        "error_code": "invalid_limit",
        "error": "limit must be an integer between 1 and 20.",
    }
