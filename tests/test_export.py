"""Export: CSV / Excel / JSON round-trips, incl. Bangla text."""
import io
import json

from leadcrm import export as ex
from leadcrm import store

LEADS = [
    {"id": 1, "business_name": "ঢাকা ফার্মেসি", "phone_raw": "01919-123456",
     "phone_normalized": "+8801919123456", "has_whatsapp": 1,
     "category": "Pharmacy", "city": "Dhaka", "area": "Gulshan",
     "address": "Road 1", "website": "https://example.com",
     "email": "", "rating": 4.5, "review_count": 25, "niche": "pharmacy",
     "product_interest": "Pharmacy OS", "status": "new",
     "pipeline_stage": "new", "outcome": "", "tags": "vip",
     "source": "maps", "contact_attempts": 0, "created_at": "2026-11-30"},
    {"id": 2, "business_name": "No Phone Shop", "phone_raw": "",
     "phone_normalized": None, "has_whatsapp": None, "category": "",
     "city": "Dhaka", "area": "", "address": "", "website": "",
     "email": "", "rating": None, "review_count": None, "niche": "",
     "product_interest": "", "status": "dead", "pipeline_stage": "closed",
     "outcome": "closed", "tags": "", "source": "web",
     "contact_attempts": 2, "created_at": "2026-11-30"},
]


def test_leads_csv_has_bom_header_and_bangla():
    out = ex.leads_to_csv(LEADS)
    assert out.startswith("\ufeff")  # BOM — Excel opens Bangla correctly
    lines = out.splitlines()
    assert lines[0].lstrip("\ufeff").startswith("ID,Business,Phone,")
    assert lines[1].startswith("1,ঢাকা ফার্মেসি,01919-123456,")
    assert "ঢাকা ফার্মেসি" in out
    assert "01919-123456" in out
    assert len(lines) == 3  # header + 2 leads


def test_leads_xlsx_round_trip():
    from openpyxl import load_workbook
    data = ex.leads_to_xlsx(LEADS)
    assert data[:2] == b"PK"  # a zip — a real .xlsx
    wb = load_workbook(io.BytesIO(data))
    ws = wb.active
    assert ws.cell(row=1, column=2).value == "Business"
    assert ws.cell(row=1, column=2).font.bold
    assert ws.cell(row=2, column=2).value == "ঢাকা ফার্মেসি"
    assert ws.cell(row=2, column=4).value == "+8801919123456"
    assert ws.cell(row=3, column=3).value in ("", None)  # no phone
    assert ws.freeze_panes == "A2"


def test_leads_json_parses_with_expected_keys():
    rows = json.loads(ex.leads_to_json(LEADS))
    assert len(rows) == 2
    assert rows[0]["business_name"] == "ঢাকা ফার্মেসি"
    assert rows[0]["phone_normalized"] == "+8801919123456"
    assert rows[1]["phone_normalized"] == ""


def test_messages_and_jobs_csv():
    msgs = [{"business_name": "ঢাকা ফার্মেসি", "phone_raw": "01919-123456",
             "direction": "in", "body": "হ্যাঁ, ডেমো দেখান",
             "status": "read", "channel": "waha",
             "created_at": "2026-11-30 10:00:00"}]
    out = ex.messages_to_csv(msgs)
    assert "হ্যাঁ, ডেমো দেখান" in out
    assert out.splitlines()[1].startswith("ঢাকা ফার্মেসি,01919-123456,in,")
    jobs = [{"id": 1, "query": "pharmacy", "city": "Dhaka", "area": "",
             "niche": "pharmacy", "source": "all", "status": "done",
             "found": 5, "saved": 5, "skipped": 0, "error": "",
             "started_at": "2026-11-30", "finished_at": "2026-11-30"}]
    assert "pharmacy,Dhaka,,pharmacy,,,all,done,5,5,0" in ex.jobs_to_csv(jobs)


def test_analytics_csv_has_sections():
    out = ex.analytics_to_csv({
        "recipients": 10, "sent": 8, "delivered": 7, "read": 5,
        "replied": 3, "converted": 1,
        "by_stage": {"new": 4, "converted": 1},
        "by_outcome": {"converted": 1, "": 9},
    })
    assert "recipients,10" in out
    assert "converted,1" in out
    assert "Leads by pipeline stage" in out
    assert "new,4" in out


def test_list_all_messages_joins_lead(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    store.init_db()
    lead_id, _ = store.upsert_lead(
        {"business_name": "ঢাকা ফার্মেসি", "phone": "+8801919123456",
         "city": "Dhaka"})
    store.save_message(lead_id, "in", "হ্যাঁ", "waha", status="read")
    store.save_message(lead_id, "out", "Hello", "waha", status="sent")
    rows = store.list_all_messages()
    assert len(rows) == 2
    assert rows[0]["business_name"] == "ঢাকা ফার্মেসি"
    assert rows[0]["phone_raw"] == "+8801919123456"
    assert rows[0]["direction"] == "in"
