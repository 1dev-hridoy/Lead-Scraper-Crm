import re

COUNTRIES = {
    "BD": {"name": "Bangladesh", "dial": "880", "lang": "bn",
           "cities": ["Dhaka", "Chattogram", "Khulna", "Rajshahi", "Sylhet",
                      "Barishal", "Rangpur", "Mymensingh", "Cumilla",
                      "Narayanganj", "Gazipur", "Cox's Bazar"],
           "mobile": r"^1[3-9]\d{8}$", "trunk": "0"},
    "IN": {"name": "India", "dial": "91", "lang": "hi",
           "cities": ["Delhi", "Mumbai", "Bengaluru", "Hyderabad", "Chennai",
                      "Kolkata", "Pune", "Ahmedabad", "Jaipur", "Lucknow"],
           "mobile": r"^[6-9]\d{9}$", "trunk": "0"},
    "PK": {"name": "Pakistan", "dial": "92", "lang": "ur",
           "cities": ["Karachi", "Lahore", "Islamabad", "Rawalpindi",
                      "Faisalabad", "Multan", "Peshawar", "Quetta"],
           "mobile": r"^3\d{9}$", "trunk": "0"},
    "NP": {"name": "Nepal", "dial": "977", "lang": "ne",
           "cities": ["Kathmandu", "Pokhara", "Lalitpur", "Biratnagar",
                      "Bharatpur", "Birgunj"],
           "mobile": r"^9[678]\d{8}$", "trunk": ""},
    "LK": {"name": "Sri Lanka", "dial": "94", "lang": "si",
           "cities": ["Colombo", "Kandy", "Galle", "Negombo", "Jaffna",
                      "Kurunegala"],
           "mobile": r"^7\d{8}$", "trunk": "0"},
    "MY": {"name": "Malaysia", "dial": "60", "lang": "ms",
           "cities": ["Kuala Lumpur", "George Town", "Johor Bahru", "Ipoh",
                      "Shah Alam", "Kuching", "Kota Kinabalu"],
           "mobile": r"^1\d{8,9}$", "trunk": "0"},
    "ID": {"name": "Indonesia", "dial": "62", "lang": "id",
           "cities": ["Jakarta", "Surabaya", "Bandung", "Medan", "Semarang",
                      "Makassar", "Palembang", "Yogyakarta"],
           "mobile": r"^8\d{8,11}$", "trunk": "0"},
    "AE": {"name": "UAE", "dial": "971", "lang": "ar",
           "cities": ["Dubai", "Abu Dhabi", "Sharjah", "Ajman", "Al Ain"],
           "mobile": r"^5\d{8}$", "trunk": "0"},
    "SA": {"name": "Saudi Arabia", "dial": "966", "lang": "ar",
           "cities": ["Riyadh", "Jeddah", "Dammam", "Mecca", "Medina",
                      "Khobar"],
           "mobile": r"^5\d{8}$", "trunk": "0"},
    "US": {"name": "United States", "dial": "1", "lang": "en",
           "cities": ["New York", "Los Angeles", "Chicago", "Houston",
                      "Phoenix", "Dallas", "Austin", "Miami", "Seattle"],
           "mobile": r"^[2-9]\d{9}$", "trunk": ""},
    "GB": {"name": "United Kingdom", "dial": "44", "lang": "en",
           "cities": ["London", "Manchester", "Birmingham", "Leeds",
                      "Glasgow", "Liverpool", "Bristol", "Sheffield"],
           "mobile": r"^7\d{9}$", "trunk": "0"},
}

DEFAULT_COUNTRY = "BD"


def country(code):
    return COUNTRIES.get((code or DEFAULT_COUNTRY).upper(),
                         COUNTRIES[DEFAULT_COUNTRY])


def country_code(code):
    code = (code or DEFAULT_COUNTRY).upper()
    return code if code in COUNTRIES else DEFAULT_COUNTRY


def country_options():
    return {code: f"{c['name']} (+{c['dial']})"
            for code, c in COUNTRIES.items()}


def normalize_phone(raw, code=DEFAULT_COUNTRY):
    if not raw:
        return None
    c = country(code)
    dial = c["dial"]
    text = str(raw).strip()
    digits = re.sub(r"\D", "", text)
    if not digits:
        return None
    if text.startswith("+"):
        national = digits[len(dial):] if digits.startswith(dial) else None
        if national is None:
            return "+" + digits if 8 <= len(digits) <= 15 else None
    elif digits.startswith(dial) and re.match(c["mobile"],
                                              digits[len(dial):]):
        national = digits[len(dial):]
    else:
        national = digits
        trunk = c["trunk"]
        if trunk and national.startswith(trunk):
            national = national[len(trunk):]
    if re.match(c["mobile"], national):
        return f"+{dial}{national}"
    if text.startswith("+") and 8 <= len(digits) <= 15:
        return "+" + digits
    return None
