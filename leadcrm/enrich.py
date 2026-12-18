import re
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import requests

from .sources_web import EMAIL_RE, UA

SOCIAL_RE = re.compile(
    r"https?://(?:www\.)?(facebook\.com|instagram\.com|"
    r"linkedin\.com/company|youtube\.com/@|tiktok\.com/@)"
    r"[A-Za-z0-9_.\-/]+", re.I)
OWNER_RE = re.compile(
    r"(?:Owner|Founder|Proprietor|Managing Director|Chairman|CEO|"
    r"Contact person)\s*[:\-]?\s*([A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,3})")
CHAT_WIDGETS = ("intercom", "crisp.chat", "tawk.to", "drift",
                "livechat", "chatwoot", "m.me/", "wa.me/")
PAGES = ("", "/contact", "/contact-us", "/about", "/about-us", "/team")


def _allowed(url):
    try:
        p = urlparse(url)
        rp = RobotFileParser()
        rp.set_url(f"{p.scheme}://{p.netloc}/robots.txt")
        rp.read()
        return rp.can_fetch(UA["User-Agent"], url)
    except Exception:
        return True


def parse_page(html, page="homepage"):
    emails = [e for e in EMAIL_RE.findall(html or "")
              if not e.lower().endswith(("@example.com", "@example.org",
                                         ".png", ".jpg"))]
    social = sorted(set(SOCIAL_RE.findall(html or "")))
    social_links = sorted({m.group(0) for m in SOCIAL_RE.finditer(html or "")})
    owner = OWNER_RE.search(re.sub(r"<[^>]+>", " ", html or ""))
    low = (html or "").lower()
    return {"emails": [(e, page) for e in dict.fromkeys(emails)],
            "social_links": social_links,
            "owner_name": owner.group(1).strip() if owner else "",
            "has_chat_widget": any(w in low for w in CHAT_WIDGETS)}


def check_mx(email):
    if not email or "@" not in email:
        return None
    domain = email.rsplit("@", 1)[1]
    try:
        import dns.resolver
        answers = dns.resolver.resolve(domain, "MX", lifetime=5)
        return 1 if len(answers) else 0
    except ImportError:
        return None
    except Exception:
        return 0


def enrich_website(website, fetch=None):
    out = {"email": "", "email_source": "", "email_mx_ok": None,
           "owner_name": "", "owner_source": "", "social_links": "",
           "signals": []}
    if not website:
        return out
    base = website if website.startswith("http") else "https://" + website
    seen_social = []
    for path in PAGES:
        url = urljoin(base.rstrip("/") + "/", path.lstrip("/")) if path else base
        try:
            if fetch:
                html = fetch(url)
            else:
                if not _allowed(url):
                    continue
                r = requests.get(url, headers=UA, timeout=12)
                if r.status_code >= 400:
                    continue
                html = r.text
        except Exception:
            continue
        if not html:
            continue
        page = path.strip("/") or "homepage"
        parsed = parse_page(html, page)
        if parsed["emails"] and not out["email"]:
            out["email"], out["email_source"] = parsed["emails"][0]
        if parsed["owner_name"] and not out["owner_name"]:
            out["owner_name"] = parsed["owner_name"]
            out["owner_source"] = page
        seen_social += parsed["social_links"]
        if parsed["has_chat_widget"]:
            out["signals"].append("chat widget present")
        if out["email"] and out["owner_name"] and seen_social:
            break
    out["social_links"] = ", ".join(dict.fromkeys(seen_social))
    if "facebook.com" in out["social_links"]:
        out["signals"].append("facebook page")
    if "instagram.com" in out["social_links"]:
        out["signals"].append("instagram")
    if out["social_links"] and "chat widget present" not in out["signals"]:
        out["signals"].append("no chat widget")
    if out["email"]:
        out["email_mx_ok"] = check_mx(out["email"])
    return out
