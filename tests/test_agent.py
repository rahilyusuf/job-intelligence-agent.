import asyncio
import json
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest
from google.adk.agents.invocation_context import InvocationContext
from google.adk.cli.utils.agent_loader import AgentLoader
from google.adk.models.llm_response import LlmResponse
from google.adk.sessions import InMemorySessionService, Session
from google.adk.tools import FunctionTool, ToolContext
from google.genai import types
from job_intelligence.jobs import JobRepository, RepositoryQueryError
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
    ("request_text", "keywords"),
    [
        ("All AI engineer jobs with 1–2 years of experience", "AI engineer"),
        ("Show me 50 jobs", ""),
    ],
)
def test_agent_examples_search_at_cap_without_clarification(
    root_agent, request_text, keywords
):
    example = f"{request_text} -> search_jobs(keywords='{keywords}', limit=20)"
    assert example in root_agent.instruction


def test_agent_instructions_warn_at_effective_search_limit(root_agent):
    instruction = root_agent.instruction
    assert "returned count equals the effective search_jobs limit" in instruction
    assert "more matches may exist" in instruction


def test_agent_instructions_distinguish_validation_from_query_failure(root_agent):
    instruction = root_agent.instruction
    assert "invalid_limit" in instruction
    assert "no query ran" in instruction
    assert "error_code starts with repository_" in instruction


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
    assert "All terms must match the title or description" in declaration.description
    assert "Use 20 for 'all' or any count above 20" in declaration.description
    assert "Years of experience" in declaration.description
    assert "not a total match" in declaration.description
    assert "error_code" in declaration.description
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


@pytest.mark.parametrize("limit", [5, 20])
def test_adk_search_returns_every_row_up_to_requested_limit(
    job_repository, sample_jobs, tool_context, limit
):
    jobs = [replace(sample_jobs[0], job_id=f"JOB-{index:03}") for index in range(limit)]
    job_repository.search.return_value = jobs
    tool = FunctionTool(build_search_jobs_tool(job_repository))

    result = asyncio.run(
        tool.run_async(
            args={"keywords": "AI engineer", "limit": limit}, tool_context=tool_context
        )
    )

    job_repository.search.assert_called_once_with(("ai", "engineer"), "", limit)
    assert set(result) == {"count", "jobs"}
    assert result["count"] == limit
    assert [job["job_id"] for job in result["jobs"]] == [job.job_id for job in jobs]


@pytest.mark.parametrize(
    ("args", "count", "warn"),
    [
        ({"keywords": "Python", "limit": 3}, 3, True),
        ({}, 10, True),
        ({"limit": 20}, 20, True),
        ({"limit": 3}, 2, False),
        ({"limit": 3}, 0, False),
        ({"limit": 21}, 0, False),
    ],
)
def test_search_warning_follows_tool_result(
    root_agent, job_repository, sample_jobs, tool_context, args, count, warn
):
    job_repository.search.return_value = [sample_jobs[0]] * count
    tool = FunctionTool(build_search_jobs_tool(job_repository))
    asyncio.run(tool.run_async(args=args, tool_context=tool_context))
    text = "These are the first matches in catalog order."
    reply = LlmResponse(content=types.ModelContent(parts=[types.Part(text=text)]))
    callback = root_agent.after_model_callback
    updated = callback(callback_context=tool_context, llm_response=reply)
    if not warn:
        assert updated is None
        return
    assert updated.content.parts[0].text == text + "\n\nMore matches may exist."
    assert callback(callback_context=tool_context, llm_response=updated) is None


def test_search_warning_only_changes_final_visible_text(
    root_agent, job_repository, sample_jobs, tool_context
):
    job_repository.search.return_value = [sample_jobs[0]]
    tool = FunctionTool(build_search_jobs_tool(job_repository))
    asyncio.run(tool.run_async(args={"limit": 1}, tool_context=tool_context))
    callback = root_agent.after_model_callback
    for reply in (
        LlmResponse(content=types.ModelContent(parts=["Partial"]), partial=True),
        LlmResponse(content=types.ModelContent(parts=["MORE MATCHES MAY EXIST."])),
        LlmResponse(
            content=types.ModelContent(
                parts=[
                    types.Part.from_function_call(
                        name="get_job", args={"job_id": "JOB-001"}
                    )
                ]
            )
        ),
        LlmResponse(error_code="unavailable"),
    ):
        assert callback(callback_context=tool_context, llm_response=reply) is None


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        (False, {"count": 0, "jobs": []}),
        (
            True,
            {
                "error_code": "repository_timeout",
                "error": "The job catalog query timed out. Please try again.",
            },
        ),
    ],
)
def test_adk_search_distinguishes_no_matches_and_query_failure(
    job_repository, tool_context, failure, expected
):
    job_repository.search.return_value = []
    if failure:
        job_repository.search.side_effect = RepositoryQueryError("repository_timeout")
    tool = FunctionTool(build_search_jobs_tool(job_repository))

    result = asyncio.run(
        tool.run_async(
            args={"keywords": "Kubernetes", "location": "Riyadh"},
            tool_context=tool_context,
        )
    )

    job_repository.search.assert_called_once_with(("kubernetes",), "riyadh", 10)
    assert result == expected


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
    job_repository.search.assert_not_called()
