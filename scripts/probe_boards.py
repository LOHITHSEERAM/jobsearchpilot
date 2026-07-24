import sys
from concurrent.futures import ThreadPoolExecutor

import httpx
import yaml

CANDIDATES = [
    "razorpay", "razorpaysoftwareprivatelimited", "phonepe", "swiggy", "zomato",
    "meesho", "cred", "dreamplug", "groww", "zerodha", "postman", "freshworks",
    "browserstack", "hasura", "chargebee", "clevertap", "mindtickle", "innovaccer",
    "darwinbox", "whatfix", "zeta", "zetasuite", "juspay", "setu", "m2pfintech",
    "decentro", "cashfree", "pinelabs", "paytm", "policybazaar", "acko", "godigit",
    "navi", "slice", "jupitermoney", "khatabook", "zepto", "blinkit", "licious",
    "urbancompany", "rapido", "porter", "delhivery", "shiprocket", "unacademy",
    "vedantu", "physicswallah", "scaler", "interviewbit", "sprinklr", "gupshup",
    "exotel", "haptik", "yellowai", "uniphore", "observeai", "atlan", "sarvam",
    "fractal", "dream11", "mpl", "nykaa", "lenskart", "boat", "healthifyme",
    "practo", "pharmeasy", "flipkart", "myntra", "wakefit", "moglix", "udaan",
    "zetwerk", "infraMarket", "turing", "harness", "postmanlabs", "rippling",
    "hackerrank", "hackerearth", "chargebeeinc", "capillarytech", "netcore",
    "moengage", "webengage", "leadsquared", "zoho", "kissflow", "facilio",
    "hasuraio", "airmeet", "chargezoom", "eightfold", "levelai", "skyflow",
    "smallcase", "wintwealth", "indmoney", "fi", "epifi", "onecard", "kredx",
    "lendingkart", "perfios", "signzy", "idfy", "hyperverge", "mfine", "cure",
    "tekion", "ather", "ola", "olaelectric", "simpl", "bharatpe", "khatabookapp",
    "toplyne", "plum", "loop", "onsurity", "vymo", "clootrack", "crayondata",
    "locus", "shipsy", "fareye", "elasticrun", "ninjacart", "arya", "dehaat",
    "spinny", "cars24", "cardekho", "droom", "vahan", "apna", "expertia",
]

ENDPOINTS = {
    "greenhouse": "https://boards-api.greenhouse.io/v1/boards/{t}/jobs",
    "lever": "https://api.lever.co/v0/postings/{t}?mode=json",
    "ashby": "https://api.ashbyhq.com/posting-api/job-board/{t}",
}


def count(payload):
    if isinstance(payload, list):
        return len(payload)
    return len(payload.get("jobs", []))


def probe(token):
    for ats, template in ENDPOINTS.items():
        try:
            response = httpx.get(template.format(t=token), timeout=12.0,
                                 follow_redirects=True)
        except httpx.HTTPError:
            continue
        if response.status_code != 200:
            continue
        try:
            total = count(response.json())
        except (ValueError, AttributeError):
            continue
        if total > 0:
            return token, ats, total
    return token, None, 0


def main():
    found = []
    with ThreadPoolExecutor(max_workers=12) as pool:
        for token, ats, total in pool.map(probe, CANDIDATES):
            if ats:
                found.append({"name": token, "ats": ats, "token": token})
                print(f"  HIT  {token:32} {ats:11} {total:4} jobs", file=sys.stderr)
            else:
                print(f"  --   {token}", file=sys.stderr)
    print(f"\n{len(found)} boards found", file=sys.stderr)
    print(yaml.safe_dump(found, sort_keys=False))


if __name__ == "__main__":
    main()
