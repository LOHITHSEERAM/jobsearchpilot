from . import ashby, greenhouse, lever, linkedin

ATS = {
    "greenhouse": greenhouse.fetch,
    "lever": lever.fetch,
    "ashby": ashby.fetch,
}

SITES = {
    "linkedin": linkedin.fetch,
}
