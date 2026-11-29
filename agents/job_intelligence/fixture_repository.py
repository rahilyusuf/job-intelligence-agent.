import json
from pathlib import Path
from typing import Any

from .jobs import Job

_FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "jobs.json"


def _load_job(record: dict[str, Any]) -> Job:
    if "job_id" in record:
        return Job(**record)
    return Job(
        job_id=record["jobId"],
        title=record["title"],
        company=record["companyName"],
        location=record["location"] or "",
        job_url=record["jobUrl"],
        description=record.get("descriptionText"),
    )


class FixtureJobRepository:
    def __init__(self) -> None:
        with _FIXTURE_PATH.open(encoding="utf-8") as fixture:
            records = json.load(fixture)
        jobs = (_load_job(record) for record in records)
        self._jobs = {job.job_id: job for job in jobs}

    def get_by_id(self, job_id: str) -> Job | None:
        return self._jobs.get(job_id)

    def search(self, terms: tuple[str, ...], location: str, limit: int) -> list[Job]:
        matches = []
        for job in self._jobs.values():
            if location not in job.location.casefold():
                continue
            title = job.title.casefold()
            description = (job.description or "").casefold()
            if all(term in title or term in description for term in terms):
                matches.append(job)
        return sorted(matches, key=lambda job: job.job_id)[:limit]
