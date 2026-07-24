from dataclasses import dataclass, field


@dataclass
class Job:
    source: str
    source_id: str
    company: str
    title: str
    url: str
    location: str | None = None
    posted_at: str | None = None
    jd_text: str | None = None


@dataclass
class Score:
    job_id: int
    score: int
    verdict: str
    matches: list[str] = field(default_factory=list)
    gaps: list[str] = field(default_factory=list)
    model: str = ""
