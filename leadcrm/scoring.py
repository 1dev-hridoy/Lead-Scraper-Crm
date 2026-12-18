import json


def _signals(lead):
    raw = lead.get("signals") or ""
    if isinstance(raw, (list, tuple)):
        return [str(s).lower() for s in raw]
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return [str(s).lower() for s in parsed]
    except Exception:
        pass
    return [s.strip().lower() for s in str(raw).split(",") if s.strip()]


def score_lead(lead):
    score, reasons = 0, []
    phone = lead.get("phone_normalized") or lead.get("phone")
    if phone:
        score += 20
        reasons.append("has phone")
    if lead.get("has_whatsapp"):
        score += 15
        reasons.append("on WhatsApp")
    if lead.get("website"):
        score += 10
        reasons.append("has website")
    if lead.get("email"):
        score += 10
        reasons.append("has email")
        if lead.get("email_mx_ok"):
            score += 5
            reasons.append("email domain accepts mail")
    rating = lead.get("rating") or 0
    if rating:
        pts = round(min(rating, 5) / 5 * 10)
        score += pts
        if rating >= 4:
            reasons.append(f"rated {rating}")
    reviews = lead.get("review_count") or 0
    if reviews:
        score += min(10, round(reviews / 20 * 10))
        if reviews >= 20:
            reasons.append(f"{reviews} reviews")
    if lead.get("address"):
        score += 5
        reasons.append("has address")
    if lead.get("owner_name"):
        score += 5
        reasons.append("owner found")
    social = lead.get("social_links") or ""
    if social:
        score += 5
        reasons.append("social page found")
    signals = _signals(lead)
    weights = {"hiring": 15, "multiple branches": 10, "chain": 10,
               "large team": 8, "shift workers": 8, "factory": 8,
               "facebook page": 8, "instagram": 6, "online selling": 8,
               "no chat widget": 8, "walk-in customers": 5,
               "open long hours": 5, "high reviews": 5}
    for sig in signals:
        if sig in weights:
            score += weights[sig]
            reasons.append(sig)
    score = max(0, min(100, score))
    tier = "hot" if score >= 65 else "warm" if score >= 40 else "cold"
    return score, tier, "; ".join(reasons)
