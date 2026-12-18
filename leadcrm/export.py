"""Export leads, messages, jobs and analytics as CSV / Excel / JSON.
"""
import csv
import io
import json
from datetime import date

LEAD_FIELDS = [
    ("id", "ID"),
    ("business_name", "Business"),
    ("phone_raw", "Phone"),
    ("phone_normalized", "Phone (WhatsApp)"),
    ("has_whatsapp", "On WhatsApp"),
    ("category", "Category"),
    ("city", "City"),
    ("area", "Area"),
    ("address", "Address"),
    ("website", "Website"),
    ("email", "Email"),
    ("rating", "Rating"),
    ("review_count", "Reviews"),
    ("niche", "Niche"),
    ("product_interest", "Product"),
    ("status", "Status"),
    ("pipeline_stage", "Pipeline stage"),
    ("outcome", "Outcome"),
    ("tags", "Tags"),
    ("source", "Source"),
    ("country", "Country"),
    ("product_type", "Product type"),
    ("score", "Score"),
    ("score_tier", "Tier"),
    ("score_reason", "Score reasons"),
    ("signals", "Signals"),
    ("owner_name", "Owner"),
    ("social_links", "Social links"),
    ("latitude", "Latitude"),
    ("longitude", "Longitude"),
    ("hours", "Hours"),
    ("email_source", "Email source"),
    ("email_mx_ok", "Email MX ok"),
    ("contact_attempts", "Contact attempts"),
    ("created_at", "Created"),
]

MESSAGE_FIELDS = [
    ("business_name", "Business"),
    ("phone_raw", "Phone"),
    ("direction", "Direction"),
    ("body", "Message"),
    ("status", "Status"),
    ("channel", "Channel"),
    ("created_at", "Sent at"),
]

JOB_FIELDS = [
    ("id", "ID"),
    ("query", "Search"),
    ("city", "City"),
    ("area", "Area"),
    ("niche", "Niche"),
    ("country", "Country"),
    ("product_type", "Product type"),
    ("source", "Source"),
    ("status", "Status"),
    ("found", "Found"),
    ("saved", "New saved"),
    ("skipped", "Skipped"),
    ("error", "Error"),
    ("started_at", "Started"),
    ("finished_at", "Finished"),
]


def _value(row, key):
    v = row.get(key)
    if v is None:
        return ""
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, (date,)):
        return v.isoformat()
    return v


def rows_to_csv(fields, rows):
    """fields: [(key, label)]; returns a str (UTF-8 BOM included)."""
    buf = io.StringIO()
    buf.write("\ufeff")
    w = csv.writer(buf)
    w.writerow([label for _k, label in fields])
    for row in rows:
        w.writerow([_value(row, key) for key, _label in fields])
    return buf.getvalue()


def rows_to_xlsx(fields, rows):
    """fields: [(key, label)]; returns .xlsx bytes."""
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    ws.title = "Leads"
    ws.append([label for _k, label in fields])
    for cell in ws[1]:
        cell.font = Font(bold=True)
    ws.freeze_panes = "A2"
    for row in rows:
        ws.append([_value(row, key) for key, _label in fields])
    for col_idx, (_key, label) in enumerate(fields, start=1):
        width = len(label) + 2
        for row in rows:
            width = max(width, len(str(_value(row, _key))) + 2)
        ws.column_dimensions[
            ws.cell(row=1, column=col_idx).column_letter].width = min(width, 50)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def rows_to_json(rows):
    return json.dumps(rows, ensure_ascii=False, indent=2, default=str)


def leads_to_csv(rows):
    return rows_to_csv(LEAD_FIELDS, rows)


def leads_to_xlsx(rows):
    return rows_to_xlsx(LEAD_FIELDS, rows)


def leads_to_json(rows):
    return rows_to_json([{k: _value(r, k) for k, _l in LEAD_FIELDS}
                         for r in rows])


def messages_to_csv(rows):
    return rows_to_csv(MESSAGE_FIELDS, rows)


def jobs_to_csv(rows):
    return rows_to_csv(JOB_FIELDS, rows)


def analytics_to_csv(analytics):
    """analytics: the dict store.get_analytics() returns."""
    lines = [("Metric", "Value")]
    for key in ("recipients", "sent", "delivered", "read", "replied",
                "converted"):
        lines.append((key, analytics.get(key, 0)))
    lines.append(("", ""))
    lines.append(("Leads by pipeline stage", ""))
    for stage, n in sorted((analytics.get("by_stage") or {}).items()):
        lines.append((stage, n))
    lines.append(("", ""))
    lines.append(("Leads by outcome", ""))
    for outcome, n in sorted((analytics.get("by_outcome") or {}).items()):
        lines.append((outcome or "none", n))
    buf = io.StringIO()
    buf.write("\ufeff")
    w = csv.writer(buf)
    w.writerows(lines)
    return buf.getvalue()


def today_stamp():
    return date.today().isoformat()
