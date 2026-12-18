from .countries import country, country_code

LOCAL_WORDS = {
    "bn": {"pharmacy": "ফার্মেসি", "repair": "মেরামত সার্ভিসিং",
           "shop": "দোকান", "company": "কোম্পানি", "hospital": "হাসপাতাল",
           "restaurant": "রেস্টুরেন্ট", "garment": "গার্মেন্টস ফ্যাক্টরি"},
    "hi": {"pharmacy": "फार्मेसी", "repair": "रिपेयर सर्विस",
           "shop": "दुकान", "company": "कंपनी", "hospital": "अस्पताल",
           "restaurant": "रेस्टोरेंट"},
    "ur": {"pharmacy": "فارمیسی", "repair": "مرمت سروس", "shop": "دکان",
           "company": "کمپنی", "hospital": "ہسپتال",
           "restaurant": "ریسٹورنٹ"},
    "ne": {"pharmacy": "फार्मेसी", "shop": "पसल", "company": "कम्पनी",
           "hospital": "अस्पताल", "restaurant": "रेस्टुरेन्ट"},
    "si": {"pharmacy": "ෆාමසිය", "shop": "සාප්පුව", "company": "සමාගම",
           "hospital": "රෝහල", "restaurant": "ආපනශාලාව"},
    "ms": {"pharmacy": "farmasi", "repair": "servis baiki", "shop": "kedai",
           "company": "syarikat", "hospital": "hospital",
           "restaurant": "restoran"},
    "id": {"pharmacy": "apotek", "repair": "servis perbaikan",
           "shop": "toko", "company": "perusahaan", "hospital": "rumah sakit",
           "restaurant": "restoran"},
    "ar": {"pharmacy": "صيدلية", "repair": "خدمة إصلاح", "shop": "متجر",
           "company": "شركة", "hospital": "مستشفى", "restaurant": "مطعم"},
}

FAMILIES = [
    {"key": "hris",
     "match": ["hris", "hr software", "hrm", "human resource", "payroll",
               "attendance software", "employee management", "hros",
               "hr desk", "hrdesk"],
     "label": "HR / payroll / attendance software",
     "targets": ["garment factory", "manufacturing company",
                 "hospital", "hotel", "logistics company",
                 "call center", "software company", "school",
                 "university", "restaurant chain", "retail chain",
                 "security services company", "cleaning services company"],
     "signals": ["hiring", "multiple branches", "large team",
                 "factory", "shift workers"],
     "angle": "attendance, payroll and leave without spreadsheets"},
    {"key": "pharmacy",
     "match": ["pharmacy", "medicine shop", "drug store", "chemist"],
     "label": "Pharmacy software",
     "targets": ["pharmacy", "medicine shop", "drug store",
                 "pharmacy chain", "hospital pharmacy"],
     "local": ["pharmacy"],
     "signals": ["chain", "high reviews", "open long hours"],
     "angle": "stock, expiry and billing in one system"},
    {"key": "repair",
     "match": ["repair", "fixpoint", "service center", "workshop",
               "servicing"],
     "label": "Repair / service-shop software",
     "targets": ["mobile repair shop", "electronics repair",
                 "computer repair", "appliance repair",
                 "car workshop", "motorcycle workshop",
                 "ac repair service", "watch repair"],
     "local": ["repair"],
     "signals": ["high reviews", "walk-in customers"],
     "angle": "job cards, customer updates and billing"},
    {"key": "chat_commerce",
     "match": ["chat commerce", "chatbot", "facebook shop",
               "messenger", "instagram shop", "ecommerce chat",
               "chatbloom", "social commerce", "online shop"],
     "label": "Chat commerce / shop messaging software",
     "targets": ["clothing store", "fashion boutique",
                 "cosmetics shop", "online shop", "gift shop",
                 "shoe store", "electronics store", "grocery store",
                 "jewellery shop", "furniture store"],
     "local": ["shop"],
     "signals": ["facebook page", "instagram", "no chat widget",
                 "online selling"],
     "angle": "never leave a customer message unanswered"},
    {"key": "restaurant",
     "match": ["restaurant", "cafe", "food", "kitchen", "pos for food"],
     "label": "Restaurant software",
     "targets": ["restaurant", "cafe", "fast food", "bakery",
                 "cloud kitchen", "catering service"],
     "local": ["restaurant"],
     "signals": ["high reviews", "multiple branches"],
     "angle": "orders, tables and billing in one place"},
    {"key": "retail_pos",
     "match": ["pos", "retail", "inventory", "shop software",
               "billing software", "sellix", "store management"],
     "label": "Retail POS / inventory software",
     "targets": ["supermarket", "grocery store", "clothing store",
                 "electronics store", "hardware store",
                 "furniture store", "cosmetics shop", "book store"],
     "local": ["shop"],
     "signals": ["chain", "high reviews"],
     "angle": "billing and stock without manual registers"},
    {"key": "clinic",
     "match": ["clinic", "hospital", "doctor", "dental", "diagnostic"],
     "label": "Clinic / hospital software",
     "targets": ["hospital", "clinic", "dental clinic",
                 "diagnostic center", "eye hospital"],
     "local": ["hospital"],
     "signals": ["multiple branches", "high reviews"],
     "angle": "appointments, patients and billing"},
    {"key": "education",
     "match": ["school", "education", "coaching", "institute",
               "student management", "lms"],
     "label": "Education software",
     "targets": ["school", "college", "coaching center",
                 "training institute", "kindergarten", "madrasa"],
     "signals": ["large team", "multiple branches"],
     "angle": "students, fees and attendance in one system"},
    {"key": "studio",
     "match": ["studio", "salon", "spa", "booking software"],
     "label": "Studio / salon booking software",
     "targets": ["photo studio", "salon", "spa", "beauty parlour",
                 "fitness gym"],
     "signals": ["high reviews", "walk-in customers"],
     "angle": "bookings and customer reminders"},
]


def classify(product_type):
    text = (product_type or "").lower()
    best, best_hits = None, 0
    for fam in FAMILIES:
        hits = sum(1 for m in fam["match"] if m in text)
        if hits > best_hits:
            best, best_hits = fam, hits
    if best:
        return best
    words = [w for w in text.replace("/", " ").split()
             if len(w) > 2 and w not in ("software", "saas", "app",
                                         "system", "tool", "platform",
                                         "management", "for")]
    base = " ".join(words) or "business"
    return {"key": "custom", "label": product_type or "Custom SaaS",
            "targets": [f"{base} company", f"{base} service",
                        f"{base} shop", "company", "business"],
            "signals": ["website", "high reviews"],
            "angle": f"software built for {base} businesses"}


def derive(product_type, code="BD", city=""):
    code = country_code(code)
    c = country(code)
    fam = classify(product_type)
    local = LOCAL_WORDS.get(c["lang"], {})
    keywords = list(fam["targets"])
    for key in fam.get("local", []):
        if local.get(key):
            keywords.append(local[key])
    if fam["key"] == "hris" and local.get("company"):
        keywords.append(local["company"])
        if local.get("garment"):
            keywords.append(local["garment"])
    seen, queries = set(), []
    for k in keywords:
        if k.lower() not in seen:
            seen.add(k.lower())
            queries.append(k)
    return {"family": fam["key"], "label": fam["label"],
            "product_type": (product_type or "").strip(),
            "country": code, "country_name": c["name"],
            "city": city or (c["cities"][0] if c["cities"] else ""),
            "cities": c["cities"], "targets": fam["targets"],
            "keywords": queries, "signals": fam["signals"],
            "angle": fam["angle"]}
