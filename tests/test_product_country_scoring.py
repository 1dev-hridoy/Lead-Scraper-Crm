import pytest

from leadcrm import store
from leadcrm.countries import normalize_phone
from leadcrm.enrich import parse_page
from leadcrm.product_types import classify, derive
from leadcrm.scraper import lat_lon_from_href
from leadcrm.scoring import score_lead
from leadcrm.sources_osm import elements_to_leads


@pytest.fixture()
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    store.init_db()
    return store


def test_phone_per_country():
    assert normalize_phone("01919-123456", "BD") == "+8801919123456"
    assert normalize_phone("098765 43210", "IN") == "+919876543210"
    assert normalize_phone("0300 1234567", "PK") == "+923001234567"
    assert normalize_phone("07123 456789", "GB") == "+447123456789"
    assert normalize_phone("(415) 555-0132", "US") == "+14155550132"
    assert normalize_phone("12345", "BD") is None


def test_product_type_derivation_no_presets():
    plan = derive("HRIS software for companies", "BD", "Dhaka")
    assert plan["family"] == "hris"
    assert "garment factory" in plan["keywords"]
    assert "hiring" in plan["signals"]
    assert derive("pharmacy software", "BD")["keywords"][-1] == "ফার্মেসি"
    assert classify("repair shop software")["key"] == "repair"
    assert classify("chat commerce for facebook shops")["key"] == "chat_commerce"
    custom = derive("veterinary clinic SaaS", "IN", "Delhi")
    assert custom["country"] == "IN" and custom["keywords"]


def test_scoring_tiers_and_reasons():
    hot, tier, reasons = score_lead({
        "phone_normalized": "+8801919123456", "has_whatsapp": 1,
        "website": "https://x.com", "email": "a@x.com",
        "email_mx_ok": 1, "rating": 4.8, "review_count": 120,
        "address": "Dhaka", "signals": ["hiring", "multiple branches"]})
    assert tier == "hot" and hot >= 65 and "hiring" in reasons
    cold, tier2, _ = score_lead({"business_name": "x"})
    assert tier2 == "cold" and cold == 0


def test_upsert_dedupe_domain_and_score(db):
    a, new = db.upsert_lead({
        "business_name": "City Pharmacy", "phone_raw": "01919123456",
        "website": "https://www.citypharmacy.com", "city": "Dhaka",
        "country": "BD", "product_type": "pharmacy software",
        "rating": 4.5, "review_count": 40, "source": "osm"})
    assert new
    b, new2 = db.upsert_lead({
        "business_name": "City Pharmacy",
        "website": "https://citypharmacy.com/contact",
        "signals": ["chain"], "source": "directory"})
    assert b == a and not new2
    lead, _ = db.get_lead(a)
    assert lead["score"] > 0 and lead["country"] == "BD"
    assert "chain" in lead["signals"]
    assert db.get_leads(country="BD", tier=lead["score_tier"])


def test_approval_gate(db):
    lead_id, _ = db.upsert_lead({
        "business_name": "Shop", "phone_raw": "01919123457",
        "source": "demo"})
    db.set_setting("wa_require_approval", "1")
    oid = db.enqueue_whatsapp(lead_id, "hello", ["Shop"])
    rows = db.list_outbox()
    assert rows[0]["held"] == 1
    assert db.approve_outbox(oid)
    assert db.list_outbox()[0]["held"] == 0


def test_osm_and_maps_parsers():
    leads = elements_to_leads([{
        "lat": 23.8, "lon": 90.4,
        "tags": {"name": "A Pharmacy", "phone": "01919123458",
                 "opening_hours": "Mo-Su 08:00-22:00",
                 "website": "https://a.example"}}],
        "Dhaka", "pharmacy", "BD")
    assert leads[0]["latitude"] == 23.8
    assert leads[0]["phone"] == "+8801919123458"
    assert lat_lon_from_href("https://maps/place/x!3d23.8!4d90.4") == (23.8, 90.4)


def test_enrich_parse():
    html = ('<a href="https://facebook.com/shop">fb</a>'
            'Contact: owner@shop.com Owner: Rahim Uddin')
    parsed = parse_page(html)
    assert parsed["emails"][0][0] == "owner@shop.com"
    assert parsed["owner_name"] == "Rahim Uddin"
    assert parsed["social_links"]
