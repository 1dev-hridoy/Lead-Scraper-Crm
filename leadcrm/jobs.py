"""Scrape job runner one background thread, start/stop via an Event
"""
import threading

from . import number_types, store
from .filters import passes_filters
from .scraper import mock_scrape, scrape_maps
from .sources_osm import scrape_osm
from .sources_places import scrape_places
from .sources_extra import scrape_directory, scrape_jobs
from .sources_web import scrape_web


ALL_SOURCES = ["maps", "osm", "web", "directory", "jobs"]

_lock = threading.Lock()
_active = {"job_id": None, "stop": None, "thread": None}


def start_job(job_id):
    with _lock:
        if _active["job_id"] is not None:
            return False, "a scrape is already running"
        job = store.get_job(job_id)
        if not job:
            return False, "job not found"
        stop = threading.Event()
        t = threading.Thread(target=_run, args=(job, stop), daemon=True)
        _active.update(job_id=job_id, stop=stop, thread=t)
        t.start()
        return True, "started"


def stop_job():
    with _lock:
        if _active["job_id"] is None:
            return False, "nothing running"
        _active["stop"].set()
        return True, "stopping…"


def active_job_id():
    return _active["job_id"]


def recover_stale():
    """App-start recovery: a job whose row still says 'running' has no
    live thread anymore (the app was restarted or stopped while it
    ran — a daemon thread does not survive a restart). Mark every such
    job stopped with a plain note, so the Jobs page never shows a ghost
    'running' job and a new scrape can start. Returns how many were
    recovered. (More than one stale row can exist: an old build left
    two behind on the PC — jobs 2 and 6, found 2026-11-30.)
    """
    rows = [j for j in store.list_jobs(limit=100)
            if j["status"] == "running"]
    for running in rows:
        store.update_job(running["id"], status="stopped",
                         error="App restarted while this job was running —"
                               " start it again to continue.",
                         finished_at=_now())
        store.append_job_log(
            running["id"],
            "Stopped: the app restarted while this job was running."
            " Nothing was lost — the leads it already saved are in"
            " the CRM.")
    return len(rows)


def _run_source(source, job, stop, on_lead, log, area, places_key,
                query=None):
    code = job.get("country") or "BD"
    args = (query or job["query"], job["city"], job["max_results"], stop,
            on_lead, log)
    kw = {"area": area, "code": code}
    if source == "maps":
        return scrape_maps(*args, **kw)
    if source == "osm":
        return scrape_osm(*args, **kw)
    if source == "web":
        return scrape_web(*args, **kw)
    if source == "directory":
        return scrape_directory(*args, **kw)
    if source == "jobs":
        return scrape_jobs(*args, **kw)
    if source == "places":
        return scrape_places(*args, api_key=places_key, area=area)
    return mock_scrape(*args, **kw)


def _run(job, stop):
    job_id = job["id"]
    log = lambda line: store.append_job_log(job_id, line)  
    try:
        area = job.get("area") or ""
        log(f"Started: {job['query']}"
            + (f" in {area}, " if area else " in ")
            + f"{job['city']} (source: {job['source']})")

        counts = {"found": 0, "saved": 0, "skipped": 0}
        min_rating = job.get("min_rating")
        min_reviews = job.get("min_reviews") or 0
        has_phone_only = bool(job.get("has_phone_only"))
        number_type = job.get("number_type") or "all"
        waha_warned = {"done": False}

        def _waha_cfg():
            cfg = store.get_all_settings()
            from . import waha
            return (cfg.get("wa_waha_url") or waha.DEFAULT_URL,
                    cfg.get("wa_waha_api_key") or "",
                    cfg.get("wa_waha_session") or waha.DEFAULT_SESSION)

        def on_lead(d):
            ok, reason = passes_filters(d, min_rating, min_reviews,
                                        has_phone_only)
            if not ok:
                counts["skipped"] += 1
                if counts["skipped"] <= 5:
                    log(f"skip: {d.get('business_name')} ({reason})")
                return False


  
            phone = d.get("phone") or d.get("phone_normalized")
            if number_type == "mobile" and not phone:
                counts["skipped"] += 1
                if counts["skipped"] <= 5:
                    log(f"skip: {d.get('business_name')} (not a mobile number)")
                return False
            if number_type == "whatsapp":
                if not phone:
                    counts["skipped"] += 1
                    if counts["skipped"] <= 5:
                        log(f"skip: {d.get('business_name')} (no number to check)")
                    return False
                on_wa = number_types.check_whatsapp(phone, _waha_cfg())
                if on_wa is True:
                    d["has_whatsapp"] = 1
                elif on_wa is False:
                    counts["skipped"] += 1
                    if counts["skipped"] <= 5:
                        log(f"skip: {d.get('business_name')} (not on WhatsApp)")
                    return False

                
                else: 
                    
                    d["has_whatsapp"] = None
                    if not waha_warned["done"]:
                        waha_warned["done"] = True
                        log("WARNING: WAHA is not reachable — WhatsApp check"
                            " skipped, saving numbers unchecked")
            d.setdefault("niche", job["niche"])
            d.setdefault("product_interest", job["product"])
            d.setdefault("country", job.get("country") or "BD")
            d.setdefault("product_type", job.get("product_type") or "")
            lead_id, is_new = store.upsert_lead(d)
            counts["found"] += 1
            if is_new:
                counts["saved"] += 1


      
                try:
                    from . import inbox
                    inbox.on_new_lead(lead_id)
                except Exception:
                    pass
            store.update_job(job_id, found=counts["found"],
                             saved=counts["saved"],
                             skipped=counts["skipped"])
            return is_new

        

        sources = (ALL_SOURCES if job["source"] == "all"
                   else [job["source"]])
        places_key = (store.get_all_settings().get("google_places_api_key")
                      or "")

        
        found = saved = 0
        errors = []
        queries = [q.strip() for q in
                   (job["query"] or "").replace(";", chr(10)).splitlines()
                   if q.strip()] or [job["query"]]
        areas = [a.strip() for a in
                 (job.get("areas") or area or "").replace(";", chr(10))
                 .splitlines() if a.strip()] or [area]
        for query in queries:
            for one_area in areas:
                for src in sources:
                    if stop.is_set() or saved >= (job["max_results"] or 100):
                        break
                    log(f"Source: {src} - {query}"
                        + (f" - {one_area}" if one_area else ""))
                    try:
                        f, s2 = _run_source(src, job, stop, on_lead, log,
                                            one_area, places_key, query)
                        found += f
                        saved += s2
                        log(f"Source {src} done: {f} found, {s2} new saved")
                    except Exception as e:
                        errors.append((src, e))
                        log(f"Source {src} failed ({e}) - continuing")
        if errors and found == 0 and not stop.is_set():
            raise errors[0][1]
        status = "stopped" if stop.is_set() else "done"
        store.update_job(job_id, status=status, found=found, saved=saved,
                         skipped=counts["skipped"], finished_at=_now())
        log(f"Finished ({status}): {found} found, {saved} new saved,"
            f" {counts['skipped']} skipped by filters")
    except Exception as e: 
        
        
         # noqa: BLE001 the job must never die silently
        store.update_job(job_id, status="error", error=str(e)[:500],
                         finished_at=_now())
        log(f"ERROR: {e}")
    finally:
        with _lock:
            if _active["job_id"] == job_id:
                _active.update(job_id=None, stop=None, thread=None)


def _now():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
