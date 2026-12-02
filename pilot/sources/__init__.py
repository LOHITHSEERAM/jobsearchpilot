from . import (amazon, ashby, atlassian, eightfold, greenhouse, instahyre, lever, linkedin,
               naukri, oraclecloud, smartrecruiters, workday)

ATS = {
    "greenhouse": greenhouse.fetch,
    "lever": lever.fetch,
    "ashby": ashby.fetch,
    # Workday is ~64.6% of crawled Indian tech postings, across 242 tenants.
    # Token is "<tenant>.<pod>/<site>", e.g. "nvidia.wd5/NVIDIAExternalCareerSite".
    "workday": workday.fetch,
    # Token is the company identifier, e.g. "PHONEPELIMITED".
    "smartrecruiters": smartrecruiters.fetch,
    # Single-employer career sites: Amazon ("<city>/<category>"), Microsoft and
    # other Eightfold sites ("<host>/<domain>"), Atlassian (token unused).
    "amazon": amazon.fetch,
    "eightfold": eightfold.fetch,
    "atlassian": atlassian.fetch,
    # Oracle Recruiting Cloud: Oracle, JPMorgan ("<host>/<siteNumber>/<locationId>").
    "oraclecloud": oraclecloud.fetch,
}

# The boards that take a `search:` term from companies.yaml.
SEARCHABLE = ("workday", "eightfold", "oraclecloud")

SITES = {
    "linkedin": linkedin.fetch,
    "instahyre": instahyre.fetch,
    # Opens the pilot's (logged-in) Chrome window: Naukri refuses plain HTTP.
    "naukri": naukri.fetch,
}
