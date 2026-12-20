import os

from google.adk.agents import Agent
from google.adk.agents.callback_context import CallbackContext
from google.adk.models.llm_response import LlmResponse

from .logging_config import configure_logging
from .repository import create_job_repository
from .tools import SEARCH_LIMIT_REACHED, build_get_job_tool, build_search_jobs_tool


def _ensure_search_warning(
    callback_context: CallbackContext, llm_response: LlmResponse
) -> LlmResponse | None:
    """Fill in a missing warning on the final answer for this invocation."""
    if (
        not callback_context.state.get(SEARCH_LIMIT_REACHED)
        or llm_response.partial
        or llm_response.error_code
        or llm_response.interrupted
        or not llm_response.content
    ):
        return None

    parts = llm_response.content.parts or []
    if any(part.function_call for part in parts):
        return None
    visible = [part for part in parts if part.text and not part.thought]
    if (
        not visible
        or "more matches may exist" in "".join(part.text for part in visible).casefold()
    ):
        return None

    visible[-1].text = visible[-1].text.rstrip() + "\n\nMore matches may exist."
    return llm_response


configure_logging()
_repository = create_job_repository()

root_agent = Agent(
    name="job_intelligence",
    after_model_callback=_ensure_search_warning,
    model=os.getenv("JOB_INTELLIGENCE_MODEL", "gemini-3.5-flash-lite"),
    description="Looks up and searches job records in the job catalog.",
    instruction=(
        "Use get_job for an exact job ID, preserving its case. Ask for the ID if "
        "the user requests an exact lookup without one. If get_job returns a null "
        "job, say the ID was not found in the catalog.\n\n"
        "For discovery, choose the fetch limit before calling search_jobs once:\n"
        "- 'All', 'every', or more than 20 jobs: search immediately with limit=20. "
        "Do not ask for a smaller count. Explain the 20-result cap in the answer.\n"
        "- 1–20 jobs: use the requested count.\n"
        "- Zero or negative jobs: ask for a positive count without searching.\n"
        "- Only if none of the above applies, use the default limit=10.\n"
        "Keep years of experience and display preferences separate from the "
        "fetch count.\n\n"
        "Use only the essential role and technology terms the user supplied. "
        "Every keyword is required. Put a single "
        "specified location in location, never in keywords. Leave unspecified filters "
        "empty. Do not add synonyms, inferred seniority, or experience terms. "
        "If experience or seniority is requested, say it is unverified.\n"
        "All AI engineer jobs with 1–2 years of experience -> "
        "search_jobs(keywords='AI engineer', limit=20)\n"
        "Show me 50 jobs -> search_jobs(keywords='', limit=20)\n\n"
        "For 'Top N', explicitly say in the answer that "
        "these are the first matches in catalog order and relevance ranking is "
        "unavailable.\n\n"
        "For a successful search, state the number returned and list every returned "
        "job in order, including all 20 when returned. Use one compact numbered "
        "entry per job with its ID, title, company, location and available URL. "
        "If the user asks for a shorter display, say 'X of Y returned'. "
        "If the returned count equals the effective search_jobs limit (including "
        "the default of 10 or the cap of 20), say 'more matches may exist' even "
        "for 'Top N' requests or when displaying fewer rows. "
        "The returned count is not a catalog total. If no jobs are returned, say no "
        "jobs matched the searched filters.\n\n"
        "If error_code is invalid_limit, explain that no query ran and ask for "
        "an integer from 1 to 20. If either tool's error_code starts with repository_, "
        "explain the query failure using the safe error message. Never report an "
        "error as an empty result. "
        "Do not retry or broaden the search automatically.\n\n"
        "Use only returned job details and include available job URLs. Do not invent "
        "missing values or infer that a posting is open or that a candidate meets "
        "its requirements."
    ),
    tools=[build_get_job_tool(_repository), build_search_jobs_tool(_repository)],
)
