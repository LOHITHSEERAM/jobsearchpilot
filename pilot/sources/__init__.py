from . import ashby, greenhouse, instahyre, lever, linkedin

ATS = {
    "greenhouse": greenhouse.fetch,
    "lever": lever.fetch,
    "ashby": ashby.fetch,
}

SITES = {
    "linkedin": linkedin.fetch,
    "instahyre": instahyre.fetch,
}
