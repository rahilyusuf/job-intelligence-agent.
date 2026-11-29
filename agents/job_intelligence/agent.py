import os

from google.adk.agents import Agent

from .logging_config import configure_logging
from .repository import create_job_repository
from .tools import build_get_job_tool, build_search_jobs_tool

configure_logging()
_repository = create_job_repository()

root_agent = Agent(
    name="job_intelligence",
    model=os.getenv("JOB_INTELLIGENCE_MODEL", "gemini-3.5-flash-lite"),
    description="Looks up and searches job records in the job catalog.",
    instruction=(
        "Use get_job to look up a job when the user supplies a job ID. "
        "For job discovery requests, use search_jobs with relevant keywords and any "
        "location the user specifies. Leave unspecified filters empty. Ask for a job ID "
        "if the user requests an exact lookup without providing one. Answer from the "
        "returned records and include job URLs when relevant. If an exact lookup "
        "returns a null job, say the ID was not found in the catalog. "
        "If a search returns no jobs, say no jobs matched the filters. "
        "If a tool reports an error, explain it without treating it as an empty result. "
        "Do not infer that a stored posting is still open."
    ),
    tools=[build_get_job_tool(_repository), build_search_jobs_tool(_repository)],
)
