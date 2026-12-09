import json
import math
import os
import re
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from server.auth import hash_password

BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = Path(os.environ.get("LBD_DB_PATH", str(BASE_DIR / "directory.db")))
SCHEMA_PATH = BASE_DIR / "schema.sql"

CAMPUS_CENTER = {
    "name": "PSG Tech (Peelamedu), Coimbatore",
    "lat": 11.0248,
    "lng": 77.0029,
}

COIMBATORE_HUBS = [
    {"id": "psg", "name": "PSG Tech (Peelamedu)", "lat": 11.0248, "lng": 77.0029},
    {"id": "gandhipuram", "name": "Gandhipuram Central", "lat": 11.0168, "lng": 76.9558},
    {"id": "rspuram", "name": "R.S. Puram", "lat": 11.0080, "lng": 76.9502},
    {"id": "racecourse", "name": "Race Course Road", "lat": 11.0011, "lng": 76.9776},
]

CATEGORIES = [
    {"id": "food", "label": "Food & Cafes", "icon": "utensils", "color": "#d95d39"},
    {"id": "services", "label": "Repair & Services", "icon": "wrench", "color": "#2b6cb0"},
    {"id": "retail", "label": "Retail & Books", "icon": "shopping-bag", "color": "#2f855a"},
    {"id": "entertainment", "label": "Entertainment", "icon": "sparkles", "color": "#805ad5"},
    {"id": "study", "label": "Study & Coworking", "icon": "book-open", "color": "#b7791f"},
]


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug or "business"


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def _parse_hhmm(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def evaluate_open_status(hours_json: str, now: datetime | None = None) -> tuple[bool, str]:
    """Return (is_open_now, today_hours_label) from weekday JSON hours."""
    try:
        hours = json.loads(hours_json or "{}")
    except Exception:
        return False, "Hours unavailable"

    now = now or datetime.now()
    day_keys = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
    idx = now.weekday()
    today_key = day_keys[idx]
    prev_key = day_keys[(idx - 1) % 7]
    now_mins = now.hour * 60 + now.minute

    prev_slot = hours.get(prev_key)
    if prev_slot and isinstance(prev_slot, dict):
        o = _parse_hhmm(prev_slot["open"])
        c = _parse_hhmm(prev_slot["close"])
        if c < o and now_mins < c:
            return True, f"Open until {prev_slot['close']} (Late-night)"

    today_slot = hours.get(today_key)
    if not today_slot or not isinstance(today_slot, dict):
        return False, "Closed today"

    open_str = today_slot.get("open", "09:00")
    close_str = today_slot.get("close", "17:00")
    o = _parse_hhmm(open_str)
    c = _parse_hhmm(close_str)

    if open_str == "00:00" and close_str == "23:59":
        return True, "Open 24 Hours"

    if c < o:
        is_open = now_mins >= o
    else:
        is_open = o <= now_mins < c

    return is_open, f"{open_str} – {close_str}"


def compute_is_late_night(hours: dict) -> int:
    """Return 1 if any day closes at or after 22:00 or wraps past midnight."""
    for slot in hours.values():
        if not slot or not isinstance(slot, dict):
            continue
        c = _parse_hhmm(slot.get("close", "17:00"))
        o = _parse_hhmm(slot.get("open", "09:00"))
        if c < o or c >= 22 * 60:
            return 1
    return 0


def init_db() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with get_connection() as conn:
        schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")
        conn.executescript(schema_sql)
        count = conn.execute("SELECT COUNT(*) FROM businesses").fetchone()[0]
        if count == 0:
            seed_data(conn)


def seed_data(conn: sqlite3.Connection) -> None:
    pw_hash = hash_password("password123")
    users = [
        ("Karthik Subramanian", "karthik@psgtech.edu.in", pw_hash, "student", "PSG Tech · Peelamedu"),
        ("Priya Natarajan", "priya@kovai.local", pw_hash, "owner", "R.S. Puram Merchants Assoc."),
        ("Arjun Krishnan", "arjun@kovai.local", pw_hash, "owner", "Avinashi Rd Business Guild"),
        ("Admin Coordinator", "admin@blockandquad.local", pw_hash, "admin", "Coimbatore Directory Moderator"),
    ]
    conn.executemany(
        "INSERT INTO users (name, email, password_hash, role, campus_affiliation) VALUES (?, ?, ?, ?, ?)",
        users,
    )
    user_rows = {
        r["email"]: r["id"]
        for r in conn.execute("SELECT id, email FROM users").fetchall()
    }
    student_id = user_rows["karthik@psgtech.edu.in"]
    priya_id = user_rows["priya@kovai.local"]
    arjun_id = user_rows["arjun@kovai.local"]
    admin_id = user_rows["admin@blockandquad.local"]

    def make_hours(mon_thu_open, mon_thu_close, fri_sat_open=None, fri_sat_close=None, sun_open=None, sun_close=None):
        f_o = fri_sat_open or mon_thu_open
        f_c = fri_sat_close or mon_thu_close
        s_o = sun_open or mon_thu_open
        s_c = sun_close or mon_thu_close
        return {
            "mon": {"open": mon_thu_open, "close": mon_thu_close},
            "tue": {"open": mon_thu_open, "close": mon_thu_close},
            "wed": {"open": mon_thu_open, "close": mon_thu_close},
            "thu": {"open": mon_thu_open, "close": mon_thu_close},
            "fri": {"open": f_o, "close": f_c},
            "sat": {"open": f_o, "close": f_c},
            "sun": {"open": s_o, "close": s_c} if s_o != "closed" else None,
        }

    businesses_seed = [
        {
            "owner_id": priya_id,
            "name": "Sree Annapoorna Sree Gowrishankar",
            "slug": "sree-annapoorna-rs-puram",
            "category": "food",
            "subcategory": "South Indian Vegetarian & Filter Coffee",
            "description": "Coimbatore's iconic heritage tiffin & meals landmark in R.S. Puram, famous for crisp ghee roast dosa, sambar idli, and brass-tumbler filter coffee.",
            "address": "75, East Arokiasamy Road, R.S. Puram, Coimbatore 641002",
            "neighborhood": "R.S. Puram",
            "lat": 11.0085,
            "lng": 76.9508,
            "price_tier": 1,
            "phone": "+91 422 254 7722",
            "email": "info@sreeannapoorna.com",
            "website": "https://www.sreeannapoorna.com",
            "instagram": "@sreeannapoorna",
            "tiktok": "",
            "facebook": "sreeannapoorna",
            "hours": make_hours("06:30", "22:30", "06:30", "23:00", "06:30", "22:30"),
            "student_discount": 0,
            "student_discount_text": "",
            "is_verified": 1,
            "is_featured": 1,
            "cover_image": "/static/images/cafe.svg",
            "tags": ["Filter Coffee", "Iconic Kovai", "Family Dining", "Budget Friendly"],
            "view_count": 845,
        },
        {
            "owner_id": arjun_id,
            "name": "Café Totaram",
            "slug": "cafe-totaram-race-course",
            "category": "food",
            "subcategory": "Heritage Cafe & All-Day Brunch",
            "description": "Beloved garden-courtyard cafe on Race Course Road serving artisan coffee, bun maska, continental platters, and evening snacks under leafy shade.",
            "address": "Beejay Center, 245/1, Race Course Road, Coimbatore 641018",
            "neighborhood": "Race Course",
            "lat": 11.0014,
            "lng": 76.9769,
            "price_tier": 2,
            "phone": "+91 422 222 1800",
            "email": "hello@cafetotaram.com",
            "website": "https://www.cafetotaram.com",
            "instagram": "@cafetotaram",
            "tiktok": "",
            "facebook": "cafetotaram",
            "hours": make_hours("08:00", "23:00", "08:00", "23:30", "08:00", "23:00"),
            "student_discount": 1,
            "student_discount_text": "10% off weekday coffee & snacks with College ID",
            "is_verified": 1,
            "is_featured": 1,
            "cover_image": "/static/images/cafe.svg",
            "tags": ["Late-Night", "Outdoor Seating", "Specialty Coffee", "Wi-Fi"],
            "view_count": 692,
        },
        {
            "owner_id": priya_id,
            "name": "That's Y Food",
            "slug": "thats-y-food-rs-puram",
            "category": "food",
            "subcategory": "Contemporary Global Kitchen",
            "description": "Long-standing R.S. Puram bistro on TV Swamy Road known for wood-fired pizzas, pastas, tandoori platters, and warm student group dinners.",
            "address": "24/49, TV Swamy Road East, R.S. Puram, Coimbatore 641002",
            "neighborhood": "R.S. Puram",
            "lat": 11.0074,
            "lng": 76.9516,
            "price_tier": 2,
            "phone": "+91 422 436 5111",
            "email": "dine@thatsyfoodcbe.in",
            "website": "https://www.thatsyfoodcbe.in",
            "instagram": "@thatsyfoodcbe",
            "tiktok": "",
            "facebook": "thatsyfoodcbe",
            "hours": make_hours("12:00", "23:00", "12:00", "23:30", "12:00", "23:00"),
            "student_discount": 1,
            "student_discount_text": "15% off lunch combos Mon–Thu with valid Student ID",
            "is_verified": 1,
            "is_featured": 0,
            "cover_image": "/static/images/tacos.svg",
            "tags": ["Late-Night", "Group Seating", "Continental", "R.S. Puram"],
            "view_count": 510,
        },
        {
            "owner_id": arjun_id,
            "name": "Haribhavanam",
            "slug": "haribhavanam-att-colony",
            "category": "food",
            "subcategory": "Kongunadu & Chettinad Cuisine",
            "description": "Renowned Coimbatore kitchen near Race Course serving traditional Kongunadu specials, nattu kozhi biryani, parotta, and homestyle South Indian curries.",
            "address": "Shop 64, Balasundaram Road, ATT Colony, Race Course, Coimbatore 641018",
            "neighborhood": "ATT Colony / Race Course",
            "lat": 11.0038,
            "lng": 76.9735,
            "price_tier": 2,
            "phone": "+91 422 222 0444",
            "email": "care@haribhavanam.com",
            "website": "https://haribhavanam.com",
            "instagram": "@haribhavanam_cbe",
            "tiktok": "",
            "facebook": "haribhavanam",
            "hours": make_hours("11:30", "23:00", "11:30", "23:30", "11:30", "23:00"),
            "student_discount": 0,
            "student_discount_text": "",
            "is_verified": 1,
            "is_featured": 0,
            "cover_image": "/static/images/ramen.svg",
            "tags": ["Kongunadu", "Late-Night", "Authentic Local", "Family Friendly"],
            "view_count": 623,
        },
        {
            "owner_id": arjun_id,
            "name": "Rolling Dough Café",
            "slug": "rolling-dough-cafe-peelamedu",
            "category": "food",
            "subcategory": "Artisan Bakery & Late-Night Cafe",
            "description": "Popular student hangout along the Peelamedu / Nehru Nagar corridor serving sourdough paninis, loaded fries, waffles, and cold brews past midnight.",
            "address": "Kalapatti Main Road, Nehru Nagar West, Civil Aerodrome Post, Coimbatore 641014",
            "neighborhood": "Peelamedu / Nehru Nagar",
            "lat": 11.0368,
            "lng": 77.0285,
            "price_tier": 1,
            "phone": "+91 422 495 2210",
            "email": "hello@rollingdough.in",
            "website": "https://rollingdough.example.in",
            "instagram": "@rollingdoughcbe",
            "tiktok": "",
            "facebook": "",
            "hours": make_hours("10:00", "00:30", "10:00", "01:30", "10:00", "00:30"),
            "student_discount": 1,
            "student_discount_text": "10% off beverages & waffles for Peelamedu college students",
            "is_verified": 1,
            "is_featured": 1,
            "cover_image": "/static/images/tacos.svg",
            "tags": ["Late-Night", "Student Favorite", "Budget Friendly", "Fast Wi-Fi"],
            "view_count": 578,
        },
        {
            "owner_id": priya_id,
            "name": "Café Blanca (Park Elanza)",
            "slug": "cafe-blanca-gandhipuram",
            "category": "food",
            "subcategory": "Dessert Lounge & Patisserie",
            "description": "Warm patisserie and espresso lounge in central Gandhipuram offering cheesecakes, croissants, and quiet corners for evening catch-ups.",
            "address": "Park Elanza, Gandhipuram, Coimbatore 641012",
            "neighborhood": "Gandhipuram",
            "lat": 11.0182,
            "lng": 76.9605,
            "price_tier": 2,
            "phone": "+91 422 249 8800",
            "email": "blanca@parkelanza.in",
            "website": "",
            "instagram": "@cafeblancacbe",
            "tiktok": "",
            "facebook": "",
            "hours": make_hours("09:00", "22:30", "09:00", "23:00", "09:30", "22:30"),
            "student_discount": 1,
            "student_discount_text": "Free coffee refill with any pastry order (Mon–Fri 2–6 PM)",
            "is_verified": 1,
            "is_featured": 0,
            "cover_image": "/static/images/market.svg",
            "tags": ["Desserts", "Central Hub", "Coffee", "Cozy"],
            "view_count": 334,
        },
        {
            "owner_id": None,
            "name": "Crossword Bookstore",
            "slug": "crossword-brookefields-mall",
            "category": "retail",
            "subcategory": "Books, Stationery & Gifts",
            "description": "Large multi-genre bookstore inside Brookefields Mall stocking fiction, engineering & competitive exam prep, stationery, board games, and Tamil literature.",
            "address": "Shop T-25, 3rd Floor, Brookefields Mall, Dr. Krishnasamy Mudaliyar Rd, Coimbatore 641001",
            "neighborhood": "Ram Nagar / R.S. Puram",
            "lat": 11.0089,
            "lng": 76.9594,
            "price_tier": 2,
            "phone": "+91 422 225 5330",
            "email": "brookefields@crossword.in",
            "website": "https://www.crossword.in",
            "instagram": "@crosswordbookstores",
            "tiktok": "",
            "facebook": "crosswordbookstores",
            "hours": make_hours("10:30", "21:30", "10:30", "22:00", "10:30", "22:00"),
            "student_discount": 1,
            "student_discount_text": "10% off academic & reference titles with Student ID",
            "is_verified": 1,
            "is_featured": 1,
            "cover_image": "/static/images/books.svg",
            "tags": ["Books", "Stationery", "Air Conditioned", "Gifts"],
            "view_count": 462,
        },
        {
            "owner_id": None,
            "name": "Vijaya Book House (Vijaya Pathippagam)",
            "slug": "vijaya-book-house-town-hall",
            "category": "retail",
            "subcategory": "Tamil Literature & Academic Books",
            "description": "Historic independent Coimbatore publisher and bookstore near Town Hall Clock Tower, treasured for Tamil classics, history, and affordable student editions.",
            "address": "No. 20, Raja Street, Near Clock Tower, Town Hall, Coimbatore 641001",
            "neighborhood": "Town Hall",
            "lat": 10.9969,
            "lng": 76.9614,
            "price_tier": 1,
            "phone": "+91 422 239 4614",
            "email": "books@vijayapathippagam.in",
            "website": "",
            "instagram": "@vijayabookhouse",
            "tiktok": "",
            "facebook": "vijayabookhousecbe",
            "hours": make_hours("09:30", "20:30", "09:30", "20:30", "10:00", "19:00"),
            "student_discount": 1,
            "student_discount_text": "15% off Tamil & English literary paperbacks for students",
            "is_verified": 1,
            "is_featured": 0,
            "cover_image": "/static/images/books.svg",
            "tags": ["Heritage Store", "Tamil Books", "Budget Friendly", "Town Hall"],
            "view_count": 389,
        },
        {
            "owner_id": priya_id,
            "name": "Meena Cycle Mart (Track & Trail)",
            "slug": "meena-cycle-mart-saibaba-colony",
            "category": "services",
            "subcategory": "Bicycle Sales & Repair",
            "description": "Authorized Track & Trail dealer on NSR Road in Saibaba Colony offering geared commuter bikes, hybrid cycles, brake tuning, and same-day flat repairs.",
            "address": "192, NSR Road, Saibaba Colony, Coimbatore 641011",
            "neighborhood": "Saibaba Colony",
            "lat": 11.0246,
            "lng": 76.9452,
            "price_tier": 1,
            "phone": "+91 422 244 5192",
            "email": "service@meenacyclemart.in",
            "website": "https://www.trackandtrail.in",
            "instagram": "@meenacyclecbe",
            "tiktok": "",
            "facebook": "",
            "hours": make_hours("09:30", "20:30", "09:30", "20:30", "10:00", "18:00"),
            "student_discount": 1,
            "student_discount_text": "20% off full cycle service & free safety check for students",
            "is_verified": 1,
            "is_featured": 0,
            "cover_image": "/static/images/bike.svg",
            "tags": ["Same-Day Service", "Commuter Cycles", "Accessories"],
            "view_count": 298,
        },
        {
            "owner_id": None,
            "name": "Galaxy Computer Land",
            "slug": "galaxy-computer-land-rs-puram",
            "category": "services",
            "subcategory": "Laptop & PC Hardware Repair",
            "description": "Reliable computer and laptop service center on T.V. Swamy Road West handling SSD/RAM upgrades, keyboard replacements, and quick diagnostics.",
            "address": "No. 108, 1st Floor, T.V. Swamy Road West, R.S. Puram, Coimbatore 641002",
            "neighborhood": "R.S. Puram",
            "lat": 11.0077,
            "lng": 76.9462,
            "price_tier": 2,
            "phone": "+91 422 254 1108",
            "email": "support@galaxycomputerland.in",
            "website": "",
            "instagram": "",
            "tiktok": "",
            "facebook": "",
            "hours": make_hours("10:00", "20:00", "10:00", "20:00", "closed", "closed"),
            "student_discount": 1,
            "student_discount_text": "Free laptop diagnostic check + 10% off SSD/RAM upgrade labor",
            "is_verified": 1,
            "is_featured": 0,
            "cover_image": "/static/images/tech.svg",
            "tags": ["Laptop Repair", "SSD Upgrades", "Transparent Pricing"],
            "view_count": 274,
        },
        {
            "owner_id": arjun_id,
            "name": "Add Ons Computer",
            "slug": "add-ons-computer-gandhipuram",
            "category": "services",
            "subcategory": "Multi-Brand Laptop Service & Parts",
            "description": "Express multi-brand laptop repair and peripheral hub along Gandhipuram 100 Feet Road—popular with engineering students for hinge, battery, and OS fixes.",
            "address": "Shop No. 40, 9th Street Extension, 100 Feet Road, Gandhipuram, Coimbatore 641012",
            "neighborhood": "Gandhipuram",
            "lat": 11.0195,
            "lng": 76.9612,
            "price_tier": 1,
            "phone": "+91 422 249 0040",
            "email": "addons@100fttech.in",
            "website": "",
            "instagram": "",
            "tiktok": "",
            "facebook": "",
            "hours": make_hours("10:00", "20:30", "10:00", "20:30", "closed", "closed"),
            "student_discount": 1,
            "student_discount_text": "₹200 off screen & battery replacements with College ID",
            "is_verified": 1,
            "is_featured": 0,
            "cover_image": "/static/images/tech.svg",
            "tags": ["100 Feet Road", "Express Fix", "Budget Friendly"],
            "view_count": 312,
        },
        {
            "owner_id": None,
            "name": "Decathlon Nava India",
            "slug": "decathlon-nava-india-peelamedu",
            "category": "retail",
            "subcategory": "Sports Gear, Cycles & Outdoor",
            "description": "Sports superstore on Avinashi Road at Nava India—minutes from PSG Tech—carrying running shoes, badminton gear, campus backpacks, and cycle workshop services.",
            "address": "19/3, Globuse Arima Galleria, Avinashi Road, Nava India, Coimbatore 641004",
            "neighborhood": "Nava India / Peelamedu",
            "lat": 11.0218,
            "lng": 76.9912,
            "price_tier": 2,
            "phone": "+91 422 256 7700",
            "email": "navaindia@decathlon.in",
            "website": "https://www.decathlon.in",
            "instagram": "@decathlon_india",
            "tiktok": "",
            "facebook": "DecathlonIndia",
            "hours": make_hours("09:30", "21:30", "09:30", "22:00", "09:30", "22:00"),
            "student_discount": 0,
            "student_discount_text": "",
            "is_verified": 1,
            "is_featured": 0,
            "cover_image": "/static/images/bike.svg",
            "tags": ["Sports Gear", "Backpacks", "Cycle Workshop", "Near PSG Tech"],
            "view_count": 504,
        },
        {
            "owner_id": None,
            "name": "SPI The Cinemas (Brookefields)",
            "slug": "spi-cinemas-brookefields",
            "category": "entertainment",
            "subcategory": "Multiplex Cinema & Snacks",
            "description": "Premier multiplex at Brookefields Mall known across Coimbatore for crisp projection, Dolby Atmos sound, and late-night Tamil, English, and regional screenings.",
            "address": "Brookefields Mall, 67-71 Dr. Krishnasamy Mudaliyar Rd, Coimbatore 641001",
            "neighborhood": "Ram Nagar / Brookefields",
            "lat": 11.0091,
            "lng": 76.9597,
            "price_tier": 2,
            "phone": "+91 422 225 5999",
            "email": "help@pvrcinemas.com",
            "website": "https://www.pvrcinemas.com",
            "instagram": "@pvrcinemas_official",
            "tiktok": "",
            "facebook": "",
            "hours": make_hours("09:00", "23:55", "09:00", "00:30", "09:00", "23:55"),
            "student_discount": 1,
            "student_discount_text": "Weekday morning student matinee offers via box office",
            "is_verified": 1,
            "is_featured": 0,
            "cover_image": "/static/images/cinema.svg",
            "tags": ["Late-Night", "Dolby Atmos", "Group Hangout"],
            "view_count": 640,
        },
        {
            "owner_id": arjun_id,
            "name": "Fun Cinemas (Cinepolis) — Fun Republic",
            "slug": "fun-cinemas-peelamedu",
            "category": "entertainment",
            "subcategory": "Cinema & Gaming Zone",
            "description": "Peelamedu's favorite student entertainment hub on Avinashi Road featuring 4 screens, arcade games, and late-evening showtimes close to PSG Tech & CIT.",
            "address": "4th Floor, Fun Republic Mall, 474 Avinashi Road, Peelamedu, Coimbatore 641004",
            "neighborhood": "Peelamedu",
            "lat": 11.0256,
            "lng": 77.0098,
            "price_tier": 2,
            "phone": "+91 422 256 9000",
            "email": "care@cinepolisindia.com",
            "website": "https://www.cinepolisindia.com",
            "instagram": "@cinepolisindia",
            "tiktok": "",
            "facebook": "",
            "hours": make_hours("09:30", "23:45", "09:30", "00:30", "09:30", "23:45"),
            "student_discount": 1,
            "student_discount_text": "Student Tuesday & afternoon combo pricing with College ID",
            "is_verified": 1,
            "is_featured": 0,
            "cover_image": "/static/images/arcade.svg",
            "tags": ["Late-Night", "Near PSG Tech", "Movies & Arcade"],
            "view_count": 595,
        },
        {
            "owner_id": priya_id,
            "name": "MyBranch Coworking Space",
            "slug": "mybranch-coworking-rs-puram",
            "category": "study",
            "subcategory": "Coworking Desks & Meeting Rooms",
            "description": "Quiet, bright shared workspace on TV Samy Road West in R.S. Puram with high-speed fiber Wi-Fi, ergonomic desks, printing, and flexible day passes.",
            "address": "TV Samy Road West, R.S. Puram, Coimbatore 641002",
            "neighborhood": "R.S. Puram",
            "lat": 11.0072,
            "lng": 76.9472,
            "price_tier": 1,
            "phone": "+91 422 420 7788",
            "email": "coimbatore@mybranch.co.in",
            "website": "https://www.mybranch.co.in",
            "instagram": "@mybranchindia",
            "tiktok": "",
            "facebook": "",
            "hours": make_hours("08:30", "21:00", "09:00", "20:00", "closed", "closed"),
            "student_discount": 1,
            "student_discount_text": "25% off student hackathon & project day passes",
            "is_verified": 1,
            "is_featured": 0,
            "cover_image": "/static/images/study.svg",
            "tags": ["Fiber Wi-Fi", "Quiet Zone", "Meeting Rooms", "Power Backup"],
            "view_count": 318,
        },
        {
            "owner_id": arjun_id,
            "name": "Innovspace Coworking (Peelamedu / Sitra)",
            "slug": "innovspace-peelamedu-sitra",
            "category": "study",
            "subcategory": "Tech Coworking & Study Hub",
            "description": "Modern tech-focused coworking hub along the Peelamedu–Sitra Avinashi Road corridor with dual-ISP gigabit internet, phone booths, and late-evening access.",
            "address": "Avinashi Road, Peelamedu – Sitra Corridor, Coimbatore 641004",
            "neighborhood": "Peelamedu / Sitra",
            "lat": 11.0315,
            "lng": 77.0185,
            "price_tier": 2,
            "phone": "+91 422 438 9911",
            "email": "hello@innovspace.in",
            "website": "https://innovspace.example.in",
            "instagram": "@innovspacecbe",
            "tiktok": "",
            "facebook": "",
            "hours": make_hours("08:00", "22:30", "08:00", "22:30", "10:00", "18:00"),
            "student_discount": 1,
            "student_discount_text": "₹199 student day pass with unlimited coffee & Wi-Fi",
            "is_verified": 1,
            "is_featured": 0,
            "cover_image": "/static/images/study.svg",
            "tags": ["Late-Night", "Gigabit Wi-Fi", "Startup Hub", "Peelamedu"],
            "view_count": 356,
        },
    ]

    biz_ids = {}
    for b in businesses_seed:
        hours_json = json.dumps(b["hours"])
        is_late = compute_is_late_night(b["hours"])
        cur = conn.execute(
            """
            INSERT INTO businesses (
                owner_id, name, slug, category, subcategory, description,
                address, neighborhood, lat, lng, price_tier,
                phone, email, website, instagram, tiktok, facebook,
                hours_json, student_discount, student_discount_text,
                is_late_night, is_verified, is_featured, cover_image,
                tags_json, view_count
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                b["owner_id"], b["name"], b["slug"], b["category"], b["subcategory"], b["description"],
                b["address"], b["neighborhood"], b["lat"], b["lng"], b["price_tier"],
                b["phone"], b["email"], b["website"], b["instagram"], b["tiktok"], b["facebook"],
                hours_json, b["student_discount"], b["student_discount_text"],
                is_late, b["is_verified"], b["is_featured"], b["cover_image"],
                json.dumps(b["tags"]), b["view_count"],
            ),
        )
        biz_id = cur.lastrowid
        biz_ids[b["slug"]] = biz_id
        conn.execute(
            "INSERT INTO business_photos (business_id, url, caption, uploaded_by) VALUES (?, ?, ?, ?)",
            (biz_id, b["cover_image"], f"{b['name']} — {b['neighborhood']}", b["owner_id"]),
        )

    reviews_seed = [
        (
            biz_ids["sree-annapoorna-rs-puram"], student_id, 5,
            "Unmatched filter coffee & ghee roast dosa in R.S. Puram",
            "Classic Coimbatore morning ritual. Quick service even during the 8:30 AM rush, and the sambar is consistently spot-on.",
            ["Filter Coffee", "Iconic Kovai", "Fast Service"], 24,
            "Nandri Karthik! Glad to serve you fresh tiffin and coffee every morning.",
            "2026-12-03 10:15:00",
            "/static/images/cafe.svg",
        ),
        (
            biz_ids["cafe-totaram-race-course"], student_id, 5,
            "Peaceful Race Course courtyard for evening coffee & reading",
            "Love the outdoor breeze after a walk around Race Course. Weekday 10% student discount works smoothly with College ID.",
            ["Outdoor Seating", "Student Discount", "Coffee"], 18,
            "Thank you! See you soon on the patio at Race Course.",
            "2026-12-04 17:40:00",
            "/static/images/cafe.svg",
        ),
        (
            biz_ids["rolling-dough-cafe-peelamedu"], student_id, 5,
            "Go-to late-night hangout near Peelamedu & PSG Tech",
            "Open past midnight during project weeks! Waffles, cold coffee, and plenty of charging points.",
            ["Late-Night", "Student Favorite", "Fast Wi-Fi"], 21,
            "Always happy to fuel Peelamedu late-night study sprints!",
            "2026-12-05 22:10:00",
            "/static/images/tacos.svg",
        ),
        (
            biz_ids["thats-y-food-rs-puram"], admin_id, 5,
            "Consistently great wood-fired pizza and pastas",
            "Warm ambience on TV Swamy Road and generous portions for group dinners.",
            ["Group Seating", "R.S. Puram"], 12, "", "", "",
        ),
        (
            biz_ids["haribhavanam-att-colony"], student_id, 5,
            "Authentic Kongunadu flavors near Race Course",
            "Their chicken pallipalayam and parotta are unbeatable in Coimbatore.",
            ["Kongunadu", "Authentic Local"], 15, "", "", "",
        ),
        (
            biz_ids["crossword-brookefields-mall"], student_id, 4,
            "Great selection of tech books and weekend reads",
            "Easy stop inside Brookefields Mall; 10% student discount on reference books is very helpful.",
            ["Books", "Student Discount"], 9, "", "", "",
        ),
        (
            biz_ids["vijaya-book-house-town-hall"], admin_id, 5,
            "Coimbatore's treasure trove for Tamil literature",
            "Remarkable catalog near Clock Tower with friendly staff who help track down rare editions.",
            ["Tamil Books", "Heritage Store"], 14, "", "", "",
        ),
        (
            biz_ids["meena-cycle-mart-saibaba-colony"], student_id, 5,
            "Tuned my geared commuter cycle in 40 minutes",
            "Honest pricing on NSR Road and the 20% student service discount made a huge difference.",
            ["Same-Day Service", "Student Discount"], 11,
            "Happy cycling around Saibaba Colony & campus, Karthik!",
            "2026-12-02 15:30:00", "",
        ),
        (
            biz_ids["galaxy-computer-land-rs-puram"], student_id, 5,
            "Upgraded my laptop NVMe SSD while I waited",
            "Clear quote upfront, no unnecessary upselling.",
            ["SSD Upgrades", "Transparent Pricing"], 8, "", "", "",
        ),
        (
            biz_ids["add-ons-computer-gandhipuram"], student_id, 4,
            "Quick hinge & fan cleaning on 100 Feet Road",
            "Lifesaver right before semester lab exams.",
            ["Express Fix", "100 Feet Road"], 7, "", "", "",
        ),
        (
            biz_ids["decathlon-nava-india-peelamedu"], student_id, 5,
            "Super convenient right on Avinashi Road",
            "Picked up running shoes and a waterproof laptop backpack between classes.",
            ["Near PSG Tech", "Sports Gear"], 13, "", "", "",
        ),
        (
            biz_ids["spi-cinemas-brookefields"], admin_id, 5,
            "Best Dolby Atmos sound and late-night shows",
            "Clean auditoriums and great caramel popcorn.",
            ["Late-Night", "Dolby Atmos"], 16, "", "", "",
        ),
        (
            biz_ids["fun-cinemas-peelamedu"], student_id, 4,
            "Easy walk or quick bus ride from Peelamedu campuses",
            "Student Tuesday pricing makes it our default weekend movie spot.",
            ["Near PSG Tech", "Late-Night"], 10, "", "", "",
        ),
        (
            biz_ids["mybranch-coworking-rs-puram"], student_id, 5,
            "Quiet desks and rock-solid fiber internet",
            "Booked a day pass for our capstone demo prep—zero distractions.",
            ["Fiber Wi-Fi", "Quiet Zone"], 9, "", "", "",
        ),
        (
            biz_ids["innovspace-peelamedu-sitra"], student_id, 5,
            "Best ₹199 student coworking pass in Peelamedu",
            "Great coffee bar, fast Wi-Fi, and easy Avinashi Road access.",
            ["Gigabit Wi-Fi", "Startup Hub"], 11, "", "", "",
        ),
    ]

    for (
        b_id, u_id, rating, title, comment, tags, helpful, reply, replied_at, photo_url
    ) in reviews_seed:
        cur = conn.execute(
            """
            INSERT INTO reviews (
                business_id, user_id, rating, title, comment, tags_json,
                helpful_count, owner_reply, owner_replied_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (b_id, u_id, rating, title, comment, json.dumps(tags), helpful, reply, replied_at),
        )
        if photo_url:
            conn.execute(
                "INSERT INTO review_photos (review_id, url, caption) VALUES (?, ?, ?)",
                (cur.lastrowid, photo_url, "Coimbatore community photo"),
            )

    promos_seed = [
        (
            biz_ids["cafe-totaram-race-course"],
            "Race Course Evening Coffee & Bun Maska Combo",
            "10% off cold brews, filter coffee, and bun maska Mon–Fri with College ID.",
            "KOVAI10", "Student Perk", 1, "2026-12-31",
        ),
        (
            biz_ids["rolling-dough-cafe-peelamedu"],
            "Midnight Study Fuel: Buy 1 Waffle, Get Cold Coffee 50% Off",
            "Valid daily from 9:30 PM to 12:30 AM for Peelamedu & Avinashi Rd students.",
            "NIGHTDOUGH", "After 9:30 PM", 1, "2026-12-31",
        ),
        (
            biz_ids["crossword-brookefields-mall"],
            "Winter Book Fair — 10% Off Reference & Fiction",
            "Show any Coimbatore college ID at Brookefields Mall billing counter.",
            "READCBE10", "Book Deal", 1, "2026-12-31",
        ),
        (
            biz_ids["meena-cycle-mart-saibaba-colony"],
            "Monsoon Brake & Gear Tune-Up Offer",
            "20% off full bicycle servicing and free air/chain lubrication on NSR Road.",
            "SAFERIDE20", "Service Offer", 1, "2026-12-31",
        ),
    ]
    conn.executemany(
        """
        INSERT INTO promotions (
            business_id, title, details, promo_code, badge_text, is_student_only, expires_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        promos_seed,
    )

    base_date = datetime(2026, 12, 9)
    events_seed = [
        (
            biz_ids["cafe-totaram-race-course"],
            "Race Course Acoustic Evening & Filter Coffee Tasting",
            "music",
            "Unplugged indie acoustic sets in the garden courtyard paired with single-estate Nilgiri & Chikmagalur pour-overs.",
            (base_date + timedelta(days=1)).strftime("%Y-%m-%d"),
            "18:30", "21:30",
            "Café Totaram", "245/1 Race Course Road, Coimbatore 641018",
            "10% off drinks with College ID", "/static/images/cafe.svg", 46, arjun_id,
        ),
        (
            biz_ids["vijaya-book-house-town-hall"],
            "Kovai Tamil & Indie Book Swap Fair",
            "sale",
            "Bring gently used paperbacks to trade with local readers, plus author meet-and-greet near Clock Tower.",
            (base_date + timedelta(days=3)).strftime("%Y-%m-%d"),
            "11:00", "17:00",
            "Vijaya Book House", "No. 20, Raja Street, Town Hall, Coimbatore 641001",
            "Extra 15% student book discount", "/static/images/books.svg", 63, admin_id,
        ),
        (
            biz_ids["meena-cycle-mart-saibaba-colony"],
            "Sunday Race Course Morning Ride & Bike Clinic",
            "workshop",
            "Community 12 km loop ride followed by a hands-on puncture patch & gear-tuning workshop.",
            (base_date + timedelta(days=4)).strftime("%Y-%m-%d"),
            "06:30", "09:00",
            "Meena Cycle Mart (Track & Trail)", "192, NSR Road, Saibaba Colony, Coimbatore 641011",
            "Free safety check & hydration", "/static/images/bike.svg", 39, priya_id,
        ),
        (
            biz_ids["innovspace-peelamedu-sitra"],
            "Peelamedu Student Startup & Portfolio Mixer",
            "community",
            "Open demo night for Coimbatore engineering & design students to showcase side projects and meet local founders.",
            (base_date + timedelta(days=6)).strftime("%Y-%m-%d"),
            "17:30", "20:30",
            "Innovspace Coworking", "Avinashi Road, Peelamedu, Coimbatore 641004",
            "Free entry + coffee with Student ID", "/static/images/study.svg", 82, arjun_id,
        ),
        (
            biz_ids["rolling-dough-cafe-peelamedu"],
            "Peelamedu Late-Night Board Games & Waffle Jam",
            "food",
            "Catan, Uno, and chess tables open till midnight with special student waffle combos.",
            (base_date + timedelta(days=8)).strftime("%Y-%m-%d"),
            "20:00", "23:45",
            "Rolling Dough Café", "Nehru Nagar West, Peelamedu, Coimbatore 641014",
            "₹99 waffle add-on with Student ID", "/static/images/tacos.svg", 58, arjun_id,
        ),
    ]
    conn.executemany(
        """
        INSERT INTO events (
            business_id, title, category, description, event_date, start_time, end_time,
            location_name, address, student_perk, image_url, rsvp_count, created_by
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        events_seed,
    )

    conn.execute(
        "INSERT INTO bookmarks (user_id, business_id) VALUES (?, ?)",
        (student_id, biz_ids["sree-annapoorna-rs-puram"]),
    )
    conn.execute(
        "INSERT INTO bookmarks (user_id, business_id) VALUES (?, ?)",
        (student_id, biz_ids["rolling-dough-cafe-peelamedu"]),
    )
    conn.commit()
