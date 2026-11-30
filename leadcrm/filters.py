"""scrape-result filters — pure functions, unit-tested
"""


def passes_filters(lead, min_rating=None, min_reviews=0, has_phone_only=False):
    """Returns (ok, reason). reason is '' when ok."""
    if has_phone_only and not lead.get("phone_normalized") \
            and not lead.get("phone"):
        return False, "no phone"
    rating = lead.get("rating")
    if min_rating is not None and rating is not None and rating < min_rating:
        return False, f"rating {rating} < {min_rating}"
    reviews = lead.get("review_count") or 0
    if min_reviews and reviews < min_reviews:
        return False, f"{reviews} reviews < {min_reviews}"
    return True, ""
