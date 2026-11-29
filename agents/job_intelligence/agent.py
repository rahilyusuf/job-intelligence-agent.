import os

from google.adk.agents import Agent

from .fixture_repository import FixtureJobRepository
from .logging_config import configure_logging
from .tools import build_get_job_tool, build_search_jobs_tool

configure_logging()
_repository = FixtureJobRepository()

root_agent = Agent(
    name="job_intelligence",
    model=os.getenv("JOB_INTELLIGENCE_MODEL", "gemini-3.5-flash-lite"),
    description="Looks up and searches job records in the local development fixture.",
    instruction=(
        "Use get_job to look up a job when the user supplies a job ID. "
        "For job discovery requests, use search_jobs with relevant keywords and any "
        "location the user specifies. Leave unspecified filters empty. Ask for a job ID "
        "if the user requests an exact lookup without providing one. Answer from the "
        "returned records and include job URLs when relevant. If an exact lookup "
        "returns a null job, say the ID was not found in the development fixture. "
        "If a search returns no jobs, say no jobs matched the filters."
    ),
    tools=[build_get_job_tool(_repository), build_search_jobs_tool(_repository)],
)
