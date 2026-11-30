"""seed message templates for the two products being sold first.
"""
from . import store, templates

SEED_TEMPLATES = [
    # ---- import your own template info i have add mine" ----
    {
        "name": "Pharmacy OS — Expiry",
        "niche": "pharmacy",
        "body": (
            "আসসালামু আলাইকুম {business}! মেয়াদোত্তীর্ণ ওষুধ শেলফে পড়ে থাকলে সেটা সরাসরি লস।\n"
            "Pharmacy OS-এ expiry alert আর FEFO থাকে, কোন ওষুধ কবে মেয়াদ শেষ হবে আগেই জানতে পারবেন।\n"
            "ডেমো দেখতে চাইলে জানাবেন।\n"
            "📞 +880 0190-000000 | 🌐 www.pharmacyos.com"
        ),
    },
    {
        "name": "Pharmacy OS — Stock",
        "niche": "pharmacy",
        "body": (
            "আসসালামু আলাইকুম {business}! কাস্টমার ওষুধ চাইলো, আপনি বললেন আছে, কিন্তু শেলফ খালি, এমন কি হয়?\n"
            "Pharmacy OS-এ বিক্রি হলেই স্টক কমে যায়, আর low-stock alert দেয় আগেই।\n"
            "ডেমো দেখতে চাইলে জানাবেন।\n"
            "📞 +880 0190-000000 | 🌐 www.pharmacyos.com"
        ),
    },
    {
        "name": "Pharmacy OS — Baki",
        "niche": "pharmacy",
        "body": (
            "আসসালামু আলাইকুম {business}! বাকির খাতা কে কত দিলো, কে কত বাকি, সব মনে রাখা কঠিন।\n"
            "Pharmacy OS-এ due আর baki ledger থাকে, কে কত বাকি আর কত আদায় হলো এক জায়গায়।\n"
            "ডেমো দেখতে চাইলে জানাবেন।\n"
            "📞 +880 0190-000000 | 🌐 www.pharmacyos.com"
        ),
    },
    {
        "name": "Pharmacy OS — Profit",
        "niche": "pharmacy",
        "body": (
            "আসসালামু আলাইকুম {business}! মাস শেষে আসল লাভ কত হলো, হিসাব মেলাতে কষ্ট হয়?\n"
            "Pharmacy OS-এ Day Book, P&L আর Balance Sheet অটো তৈরি হয়।\n"
            "ডেমো দেখতে চাইলে জানাবেন।\n"
            "📞 +880 0190-000000 | 🌐 www.pharmacyos.com"
        ),
    },
    {
        "name": "Pharmacy OS — Counter",
        "niche": "pharmacy",
        "body": (
            "আসসালামু আলাইকুম {business}! কাউন্টারে ভিড়ের সময় দ্রুত বিক্রি করতে চান?\n"
            "Pharmacy OS-এ barcode scan POS, Cash, bKash, Nagad, Rocket, Card আর thermal receipt আছে।\n"
            "ডেমো দেখতে চাইলে জানাবেন।\n"
            "📞 +880 0190-000000 | 🌐 www.pharmacyos.com"
        ),
    },
    # ---- FixPoint (mobile repair) — niche "mobile-repair" ----
    {
        "name": "FixPoint — Job status",
        "niche": "mobile-repair",
        "body": (
            "আসসালামু আলাইকুম {business}! \"ভাই, ফোন হইছে?\" এই ফোনটা দিনে কতবার আসে?\n"
            "FixPoint-এ repair job-এর 8-step pipeline থাকে, কোন ফোন কোন ধাপে আছে এক নজরে দেখা যায়।\n"
            "ডেমো দেখতে চাইলে জানাবেন।\n"
            "📞 +880 0190-000000 | 🌐 fixpoint.utilitybd.site"
        ),
    },
    {
        "name": "FixPoint — Quotation",
        "niche": "mobile-repair",
        "body": (
            "আসসালামু আলাইকুম {business}! মেরামতের দাম নিয়ে কাস্টমারের সাথে ঝামেলা হয়?\n"
            "FixPoint-এ quotation থেকে job হয়, দাম আর কাজের পুরো history থাকে।\n"
            "ডেমো দেখতে চাইলে জানাবেন।\n"
            "📞 +880 0190-000000 | 🌐 fixpoint.utilitybd.site"
        ),
    },
    {
        "name": "FixPoint — Baki",
        "niche": "mobile-repair",
        "body": (
            "আসসালামু আলাইকুম {business}! কাস্টমার অর্ধেক দিলো, বাকিটা বাকি, হিসাব কোথায়?\n"
            "FixPoint-এ due আর baki ledger আছে, partial collection-ও রেকর্ড হয়।\n"
            "ডেমো দেখতে চাইলে জানাবেন।\n"
            "📞 +880 0190-000000 | 🌐 fixpoint.utilitybd.site"
        ),
    },
    {
        "name": "FixPoint — Technician",
        "niche": "mobile-repair",
        "body": (
            "আসসালামু আলাইকুম {business}! মাস শেষে কোন টেকনিশিয়ান কত কাজ করলো আর কত কমিশন পাবে?\n"
            "FixPoint-এ technician commission-এর হিসাব থাকে, আর 19 standard + 32 advanced report আছে।\n"
            "ডেমো দেখতে চাইলে জানাবেন।\n"
            "📞 +880 0190-000000 | 🌐 fixpoint.utilitybd.site"
        ),
    },
    {
        "name": "FixPoint — Warranty",
        "niche": "mobile-repair",
        "body": (
            "আসসালামু আলাইকুম {business}! Warranty claim আসলে রেকর্ড না থাকলে কে দেবে?\n"
            "FixPoint-এ warranty আর warranty claim-এর রেকর্ড থাকে।\n"
            "ডেমো দেখতে চাইলে জানাবেন।\n"
            "📞 +880 0190-000000 | 🌐 fixpoint.utilitybd.site"
        ),
    },
]


def seed_templates():
    """Insert the seed templates that are missing (matched by name).
    Returns (added, skipped)."""
    store.init_db()
    added = skipped = 0
    for t in SEED_TEMPLATES:
        if templates.get_template_by_name(t["name"]) is not None:
            skipped += 1
            continue
        templates.add_template(t["name"], t["body"], niche=t["niche"])
        added += 1
    return added, skipped


if __name__ == "__main__":
    added, skipped = seed_templates()
    print(f"seeded {added} templates, {skipped} already present")
    for t in templates.list_templates():
        print(f"  #{t['id']} [{t['niche'] or 'general'}] {t['name']}")
