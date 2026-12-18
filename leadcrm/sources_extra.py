import re
import time

from .countries import country
from .sources_web import extract_site, search_web

DIRECTORY_SITES = ["yellowpages", "justdial", "sulekha", "bproperty",
                   "bangladeshyp", "tradeindia", "indiamart", "yelp",
                   "tripadvisor", "hotfrog", "cylex", "brownbook"]
JOB_SITES = ["bdjobs.com", "linkedin.com/jobs", "indeed.com",
             "glassdoor.com", "rozee.pk", "naukri.com", "jobstreet",
             "merojob.com", "topjobs.lk"]


def _run_queries(queries, city, max_results, stop_event, on_lead, log,
                 source, signals, code="BD"):
    found = saved = 0
    limit = int(max_results or 100)
    seen = set()
    for q in queries:
        if stop_event.is_set() or found >= limit:
            break
        try:
            links = search_web(q, max(10, limit * 2))
        except Exception as e:
            log(f"{source}: search not answering ({e}) — skipping")
            return found, saved
        for url, title in links:
            if stop_event.is_set() or found >= limit:
                break
            if url in seen:
                continue
            seen.add(url)
            try:
                site = extract_site(url, code)
            except Exception:
                continue
            if not site:
                continue
            d = {"business_name": site["name"],
                 "phone_raw": site["phone_raw"], "phone": site["phone"],
                 "email": site["email"], "website": url, "address": "",
                 "category": title[:80], "rating": None,
                 "review_count": 0, "city": city, "source": source,
                 "signals": list(signals)}
            found += 1
            if on_lead(d):
                saved += 1
            log(f"#{found} {d['business_name']} — {source}")
            time.sleep(0.5)
    return found, saved


def scrape_directory(query, city, max_results, stop_event, on_lead, log,
                     area="", code="BD"):
    place = f"{area}, {city}" if area else city
    queries = [f"{query} {place} contact phone",
               f"{query} {place} directory listing"]
    return _run_queries(queries, city, max_results, stop_event, on_lead,
                        log, "directory", [], code)


def scrape_jobs(query, city, max_results, stop_event, on_lead, log,
                area="", code="BD"):
    cname = country(code)["name"]
    place = f"{area}, {city}" if area else city
    queries = [f"hiring HR manager {place} {cname}",
               f"job vacancy admin officer {place}",
               f"{query} company hiring {place}"]
    return _run_queries(queries, city, max_results, stop_event, on_lead,
                        log, "job-posting", ["hiring"], code)


def parse_hiring_title(title):
    m = re.search(r"(?:at|@|-)\s*([A-Z][\w&.\- ]{2,60})$", title or "")
    return m.group(1).strip() if m else ""
