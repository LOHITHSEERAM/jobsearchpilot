"""Application-form adapters, one per ATS.

Each adapter knows three things about its ATS and nothing else: where the
form lives, how to read its fields into the planner's normalised shape, and how
to put a planned value into each kind of control and read it back. Deciding
WHAT to type is pilot.forms' job, not an adapter's.
"""
from . import ashby, greenhouse, lever

ADAPTERS = {"greenhouse": greenhouse.Greenhouse, "lever": lever.Lever, "ashby": ashby.Ashby}
APPLYABLE = tuple(ADAPTERS)


def for_job(job, companies):
    """The adapter for a job row, or None when its source has no fillable form."""
    cls = ADAPTERS.get(job.get("source"))
    return cls.for_job(job, companies) if cls else None
