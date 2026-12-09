import base64
import json
import os
import re
import secrets
from datetime import datetime
from http import cookies
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from server.auth import (
    SESSION_COOKIE_NAME,
    create_session,
    delete_session,
    get_user_by_session,
    hash_password,
    verify_password,
)
from server.db import (
    BASE_DIR,
    CAMPUS_CENTER,
    CATEGORIES,
    COIMBATORE_HUBS,
    compute_is_late_night,
    evaluate_open_status,
    get_connection,
    haversine_km,
    slugify,
)

UPLOADS_DIR = BASE_DIR / "uploads"
UPLOADS_DIR.mkdir(parents=True, exist_ok=True)


class APIError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def parse_cookies_header(cookie_header: str | None) -> dict[str, str]:
    if not cookie_header:
        return {}
    c = cookies.SimpleCookie()
    try:
        c.load(cookie_header)
    except Exception:
        return {}
    return {k: v.value for k, v in c.items()}


def get_current_user(conn, headers) -> dict | None:
    cookie_map = parse_cookies_header(headers.get("Cookie"))
    token = cookie_map.get(SESSION_COOKIE_NAME)
    if not token:
        auth_header = headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            token = auth_header[7:].strip()
    return get_user_by_session(conn, token)


def _enrich_business_row(conn, row, ref_lat: float, ref_lng: float, bookmarked_ids: set[int]) -> dict:
    b_id = row["id"]
    stats = conn.execute(
        "SELECT COALESCE(AVG(rating), 0) AS avg_rating, COUNT(*) AS review_count FROM reviews WHERE business_id = ?",
        (b_id,),
    ).fetchone()
    promos = conn.execute(
        """
        SELECT id, title, details, promo_code, badge_text, is_student_only, expires_at
        FROM promotions
        WHERE business_id = ? AND is_active = 1
        ORDER BY id DESC
        """,
        (b_id,),
    ).fetchall()

    is_open_now, today_hours = evaluate_open_status(row["hours_json"])
    dist_km = round(haversine_km(ref_lat, ref_lng, row["lat"], row["lng"]), 2)
    walk_mins = max(1, round((dist_km / 4.8) * 60))

    try:
        hours_obj = json.loads(row["hours_json"])
    except Exception:
        hours_obj = {}
    try:
        tags = json.loads(row["tags_json"] or "[]")
    except Exception:
        tags = []

    return {
        "id": b_id,
        "owner_id": row["owner_id"],
        "name": row["name"],
        "slug": row["slug"],
        "category": row["category"],
        "subcategory": row["subcategory"],
        "description": row["description"],
        "address": row["address"],
        "neighborhood": row["neighborhood"],
        "lat": row["lat"],
        "lng": row["lng"],
        "price_tier": row["price_tier"],
        "price_label": "₹" * max(1, min(3, row["price_tier"])),
        "phone": row["phone"],
        "email": row["email"],
        "website": row["website"],
        "instagram": row["instagram"],
        "tiktok": row["tiktok"],
        "facebook": row["facebook"],
        "hours": hours_obj,
        "is_open_now": is_open_now,
        "today_hours": today_hours,
        "student_discount": bool(row["student_discount"]),
        "student_discount_text": row["student_discount_text"],
        "is_late_night": bool(row["is_late_night"]),
        "is_verified": bool(row["is_verified"]),
        "is_featured": bool(row["is_featured"]),
        "cover_image": row["cover_image"],
        "tags": tags,
        "view_count": row["view_count"],
        "avg_rating": round(float(stats["avg_rating"]), 1) if stats["review_count"] else 0.0,
        "review_count": stats["review_count"],
        "distance_km": dist_km,
        "walk_minutes": walk_mins,
        "is_bookmarked": b_id in bookmarked_ids,
        "promotions": [dict(p) for p in promos],
        "created_at": row["created_at"],
    }


def _save_base64_image(data_url: str, original_name: str = "upload.png") -> str:
    match = re.match(r"^data:image/(png|jpeg|jpg|webp|gif|svg\+xml);base64,(.+)$", data_url, re.IGNORECASE | re.DOTALL)
    if not match:
        raise APIError(400, "Invalid image data URL. Supported formats: PNG, JPG, WEBP, GIF, SVG.")
    ext = match.group(1).lower().replace("jpeg", "jpg").replace("svg+xml", "svg")
    raw_b64 = match.group(2)
    try:
        raw_bytes = base64.b64decode(raw_b64, validate=True)
    except Exception:
        raise APIError(400, "Corrupted base64 image payload.")
    if len(raw_bytes) > 5 * 1024 * 1024:
        raise APIError(400, "Image exceeds 5 MB upload limit.")
    safe_stem = re.sub(r"[^a-zA-Z0-9_-]", "", Path(original_name).stem)[:24] or "photo"
    filename = f"{safe_stem}_{secrets.token_hex(6)}.{ext}"
    out_path = UPLOADS_DIR / filename
    out_path.write_bytes(raw_bytes)
    return f"/uploads/{filename}"


def handle_api_request(method: str, full_path: str, headers, body_bytes: bytes) -> tuple[int, dict, list[tuple[str, str]]]:
    """Dispatch REST API request and return (status_code, json_payload, extra_headers)."""
    parsed = urlparse(full_path)
    path = parsed.path.rstrip("/") or "/"
    qs = parse_qs(parsed.query)
    extra_headers: list[tuple[str, str]] = []

    def q_val(key: str, default: str = "") -> str:
        vals = qs.get(key)
        return vals[0].strip() if vals else default

    def read_json() -> dict:
        if not body_bytes:
            return {}
        try:
            data = json.loads(body_bytes.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("JSON body must be an object")
            return data
        except Exception:
            raise APIError(400, "Invalid JSON request body.")

    with get_connection() as conn:
        user = get_current_user(conn, headers)
        bookmarked_ids: set[int] = set()
        if user:
            bookmarked_ids = {
                r["business_id"]
                for r in conn.execute("SELECT business_id FROM bookmarks WHERE user_id = ?", (user["id"],)).fetchall()
            }

        # --- HEALTH & CONFIG ---
        if method == "GET" and path == "/api/health":
            cnt = conn.execute("SELECT COUNT(*) FROM businesses").fetchone()[0]
            return 200, {"status": "ok", "businesses": cnt}, extra_headers

        if method == "GET" and path == "/api/config":
            return 200, {
                "campus": CAMPUS_CENTER,
                "hubs": COIMBATORE_HUBS,
                "categories": CATEGORIES,
                "demo_accounts": [
                    {"label": "Student (Karthik · PSG Tech)", "email": "karthik@psgtech.edu.in", "password": "password123", "role": "student"},
                    {"label": "Owner (Priya · R.S. Puram)", "email": "priya@kovai.local", "password": "password123", "role": "owner"},
                    {"label": "Admin Coordinator", "email": "admin@blockandquad.local", "password": "password123", "role": "admin"},
                ],
            }, extra_headers

        # --- AUTH ---
        if method == "GET" and path == "/api/auth/me":
            return 200, {"user": user}, extra_headers

        if method == "POST" and path == "/api/auth/register":
            data = read_json()
            name = (data.get("name") or "").strip()
            email = (data.get("email") or "").strip().lower()
            password = data.get("password") or ""
            role = (data.get("role") or "student").strip().lower()
            affiliation = (data.get("campus_affiliation") or "").strip()
            if role not in ("student", "owner"):
                role = "student"
            if not name or not email or len(password) < 6:
                raise APIError(400, "Name, valid email, and password (min 6 chars) are required.")
            existing = conn.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
            if existing:
                raise APIError(409, "An account with this email already exists.")
            cur = conn.execute(
                "INSERT INTO users (name, email, password_hash, role, campus_affiliation) VALUES (?, ?, ?, ?, ?)",
                (name, email, hash_password(password), role, affiliation),
            )
            conn.commit()
            uid = cur.lastrowid
            token = create_session(conn, uid)
            extra_headers.append(("Set-Cookie", f"{SESSION_COOKIE_NAME}={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age=604800"))
            return 201, {
                "user": {
                    "id": uid,
                    "name": name,
                    "email": email,
                    "role": role,
                    "campus_affiliation": affiliation,
                }
            }, extra_headers

        if method == "POST" and path == "/api/auth/login":
            data = read_json()
            email = (data.get("email") or "").strip().lower()
            password = data.get("password") or ""
            row = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
            if not row or not verify_password(password, row["password_hash"]):
                raise APIError(401, "Invalid email or password.")
            token = create_session(conn, row["id"])
            extra_headers.append(("Set-Cookie", f"{SESSION_COOKIE_NAME}={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age=604800"))
            return 200, {
                "user": {
                    "id": row["id"],
                    "name": row["name"],
                    "email": row["email"],
                    "role": row["role"],
                    "campus_affiliation": row["campus_affiliation"],
                }
            }, extra_headers

        if method == "POST" and path == "/api/auth/logout":
            cookie_map = parse_cookies_header(headers.get("Cookie"))
            delete_session(conn, cookie_map.get(SESSION_COOKIE_NAME))
            extra_headers.append(("Set-Cookie", f"{SESSION_COOKIE_NAME}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"))
            return 200, {"ok": True}, extra_headers

        # --- IMAGE UPLOAD ---
        if method == "POST" and path == "/api/upload":
            if not user:
                raise APIError(401, "Please sign in to upload photos.")
            data = read_json()
            data_url = data.get("data_url") or ""
            filename = data.get("filename") or "photo.png"
            url = _save_base64_image(data_url, filename)
            return 201, {"url": url}, extra_headers

        # --- AUTOCOMPLETE SUGGESTIONS ---
        if method == "GET" and path == "/api/search/suggest":
            q = q_val("q").lower()
            if not q:
                # Return popular quick suggestions
                featured = conn.execute(
                    "SELECT id, name, category, neighborhood FROM businesses WHERE is_featured = 1 ORDER BY view_count DESC LIMIT 4"
                ).fetchall()
                return 200, {
                    "suggestions": [
                        {"type": "business", "id": r["id"], "label": r["name"], "sub": f"{r['category'].title()} · {r['neighborhood']}"}
                        for r in featured
                    ]
                }, extra_headers

            suggestions = []
            for cat in CATEGORIES:
                if q in cat["label"].lower() or q in cat["id"].lower():
                    suggestions.append({
                        "type": "category",
                        "id": cat["id"],
                        "label": cat["label"],
                        "sub": "Category filter",
                    })

            biz_rows = conn.execute(
                """
                SELECT id, name, category, subcategory, neighborhood, tags_json, student_discount_text
                FROM businesses
                WHERE LOWER(name) LIKE ? OR LOWER(subcategory) LIKE ? OR LOWER(neighborhood) LIKE ?
                   OR LOWER(tags_json) LIKE ? OR LOWER(student_discount_text) LIKE ?
                ORDER BY is_featured DESC, view_count DESC
                LIMIT 6
                """,
                tuple([f"%{q}%"] * 5),
            ).fetchall()
            for r in biz_rows:
                suggestions.append({
                    "type": "business",
                    "id": r["id"],
                    "label": r["name"],
                    "sub": f"{r['subcategory']} · {r['neighborhood']}",
                })

            ev_rows = conn.execute(
                "SELECT id, title, event_date, location_name FROM events WHERE LOWER(title) LIKE ? OR LOWER(description) LIKE ? LIMIT 3",
                (f"%{q}%", f"%{q}%"),
            ).fetchall()
            for r in ev_rows:
                suggestions.append({
                    "type": "event",
                    "id": r["id"],
                    "label": r["title"],
                    "sub": f"Event · {r['event_date']} @ {r['location_name']}",
                })
            return 200, {"suggestions": suggestions[:9]}, extra_headers

        # --- BUSINESSES LIST & CREATE ---
        if method == "GET" and path == "/api/businesses":
            try:
                ref_lat = float(q_val("lat", str(CAMPUS_CENTER["lat"])))
                ref_lng = float(q_val("lng", str(CAMPUS_CENTER["lng"])))
            except ValueError:
                ref_lat, ref_lng = CAMPUS_CENTER["lat"], CAMPUS_CENTER["lng"]

            q_text = q_val("q").lower()
            category = q_val("category")
            price = q_val("price")
            min_rating_str = q_val("min_rating")
            open_now_flag = q_val("open_now") in ("1", "true", "yes")
            late_night_flag = q_val("late_night") in ("1", "true", "yes")
            student_flag = q_val("student_discount") in ("1", "true", "yes")
            featured_flag = q_val("featured") in ("1", "true", "yes")
            verified_flag = q_val("verified") in ("1", "true", "yes")
            radius_str = q_val("radius_km")
            sort_by = q_val("sort", "featured")

            rows = conn.execute("SELECT * FROM businesses").fetchall()
            results = []
            for r in rows:
                item = _enrich_business_row(conn, r, ref_lat, ref_lng, bookmarked_ids)
                if q_text:
                    haystack = " ".join([
                        item["name"], item["subcategory"], item["description"],
                        item["neighborhood"], item["address"], item["student_discount_text"],
                        " ".join(item["tags"]),
                    ]).lower()
                    if q_text not in haystack:
                        continue
                if category and category != "all":
                    cats = [c.strip() for c in category.split(",") if c.strip()]
                    if item["category"] not in cats:
                        continue
                if price:
                    tiers = [int(p) for p in price.split(",") if p.strip().isdigit()]
                    if tiers and item["price_tier"] not in tiers:
                        continue
                if min_rating_str:
                    try:
                        if item["avg_rating"] < float(min_rating_str):
                            continue
                    except ValueError:
                        pass
                if open_now_flag and not item["is_open_now"]:
                    continue
                if late_night_flag and not item["is_late_night"]:
                    continue
                if student_flag and not item["student_discount"]:
                    continue
                if featured_flag and not item["is_featured"]:
                    continue
                if verified_flag and not item["is_verified"]:
                    continue
                if radius_str:
                    try:
                        if item["distance_km"] > float(radius_str):
                            continue
                    except ValueError:
                        pass
                results.append(item)

            if sort_by == "rating":
                results.sort(key=lambda x: (x["avg_rating"], x["review_count"]), reverse=True)
            elif sort_by == "distance":
                results.sort(key=lambda x: x["distance_km"])
            elif sort_by == "reviews":
                results.sort(key=lambda x: (x["review_count"], x["avg_rating"]), reverse=True)
            elif sort_by == "newest":
                results.sort(key=lambda x: x["id"], reverse=True)
            else:
                results.sort(key=lambda x: (x["is_featured"], x["avg_rating"], x["review_count"]), reverse=True)

            return 200, {"businesses": results, "total": len(results)}, extra_headers

        if method == "POST" and path == "/api/businesses":
            if not user:
                raise APIError(401, "Sign in as a business owner or admin to list a business.")
            if user["role"] not in ("owner", "admin"):
                raise APIError(403, "Only business owner or admin accounts can create listings.")
            data = read_json()
            name = (data.get("name") or "").strip()
            category = (data.get("category") or "food").strip().lower()
            description = (data.get("description") or "").strip()
            address = (data.get("address") or "").strip()
            if not name or not description or not address:
                raise APIError(400, "Business name, description, and address are required.")

            base_slug = slugify(name)
            slug = base_slug
            suffix = 2
            while conn.execute("SELECT 1 FROM businesses WHERE slug = ?", (slug,)).fetchone():
                slug = f"{base_slug}-{suffix}"
                suffix += 1

            hours = data.get("hours") or {
                d: {"open": "09:00", "close": "21:00"} for d in ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
            }
            hours_json = json.dumps(hours)
            is_late = compute_is_late_night(hours)
            cover_image = (data.get("cover_image") or "").strip() or f"/static/images/{'cafe' if category == 'food' else 'study'}.svg"
            if cover_image.startswith("data:image/"):
                cover_image = _save_base64_image(cover_image, f"{slug}.png")

            lat = float(data.get("lat") or CAMPUS_CENTER["lat"] + 0.001)
            lng = float(data.get("lng") or CAMPUS_CENTER["lng"] - 0.001)
            price_tier = max(1, min(3, int(data.get("price_tier") or 2)))
            tags = data.get("tags") or []
            if isinstance(tags, str):
                tags = [t.strip() for t in tags.split(",") if t.strip()]

            is_verified = 1 if user["role"] == "admin" else 0
            cur = conn.execute(
                """
                INSERT INTO businesses (
                    owner_id, name, slug, category, subcategory, description,
                    address, neighborhood, lat, lng, price_tier,
                    phone, email, website, instagram, tiktok, facebook,
                    hours_json, student_discount, student_discount_text,
                    is_late_night, is_verified, is_featured, cover_image, tags_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    user["id"], name, slug, category, (data.get("subcategory") or category.title()).strip(),
                    description, address, (data.get("neighborhood") or "Coimbatore").strip(),
                    lat, lng, price_tier,
                    (data.get("phone") or "").strip(), (data.get("email") or "").strip(),
                    (data.get("website") or "").strip(), (data.get("instagram") or "").strip(),
                    (data.get("tiktok") or "").strip(), (data.get("facebook") or "").strip(),
                    hours_json, 1 if data.get("student_discount") else 0,
                    (data.get("student_discount_text") or "").strip(),
                    is_late, is_verified, 1 if (user["role"] == "admin" and data.get("is_featured")) else 0,
                    cover_image, json.dumps(tags),
                ),
            )
            conn.commit()
            b_id = cur.lastrowid
            conn.execute(
                "INSERT INTO business_photos (business_id, url, caption, uploaded_by) VALUES (?, ?, ?, ?)",
                (b_id, cover_image, f"{name} cover photo", user["id"]),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM businesses WHERE id = ?", (b_id,)).fetchone()
            return 201, {"business": _enrich_business_row(conn, row, CAMPUS_CENTER["lat"], CAMPUS_CENTER["lng"], bookmarked_ids)}, extra_headers

        # --- BUSINESS DETAIL / UPDATE / ADMIN ---
        m_biz = re.match(r"^/api/businesses/(\d+)$", path)
        if m_biz:
            b_id = int(m_biz.group(1))
            row = conn.execute("SELECT * FROM businesses WHERE id = ?", (b_id,)).fetchone()
            if not row:
                raise APIError(404, "Business not found.")

            if method == "GET":
                conn.execute("UPDATE businesses SET view_count = view_count + 1 WHERE id = ?", (b_id,))
                conn.commit()
                row = conn.execute("SELECT * FROM businesses WHERE id = ?", (b_id,)).fetchone()
                try:
                    ref_lat = float(q_val("lat", str(CAMPUS_CENTER["lat"])))
                    ref_lng = float(q_val("lng", str(CAMPUS_CENTER["lng"])))
                except ValueError:
                    ref_lat, ref_lng = CAMPUS_CENTER["lat"], CAMPUS_CENTER["lng"]

                biz = _enrich_business_row(conn, row, ref_lat, ref_lng, bookmarked_ids)
                photos = [
                    dict(p) for p in conn.execute(
                        "SELECT id, url, caption, created_at FROM business_photos WHERE business_id = ? ORDER BY id DESC",
                        (b_id,),
                    ).fetchall()
                ]
                rev_rows = conn.execute(
                    """
                    SELECT r.*, u.name AS user_name, u.campus_affiliation AS user_affiliation
                    FROM reviews r
                    JOIN users u ON u.id = r.user_id
                    WHERE r.business_id = ?
                    ORDER BY r.helpful_count DESC, r.id DESC
                    """,
                    (b_id,),
                ).fetchall()
                reviews = []
                breakdown = {"5": 0, "4": 0, "3": 0, "2": 0, "1": 0}
                for rv in rev_rows:
                    breakdown[str(rv["rating"])] = breakdown.get(str(rv["rating"]), 0) + 1
                    rv_photos = [
                        dict(rp) for rp in conn.execute(
                            "SELECT id, url, caption FROM review_photos WHERE review_id = ?", (rv["id"],)
                        ).fetchall()
                    ]
                    try:
                        rv_tags = json.loads(rv["tags_json"] or "[]")
                    except Exception:
                        rv_tags = []
                    reviews.append({
                        "id": rv["id"],
                        "business_id": rv["business_id"],
                        "user_id": rv["user_id"],
                        "user_name": rv["user_name"],
                        "user_affiliation": rv["user_affiliation"],
                        "rating": rv["rating"],
                        "title": rv["title"],
                        "comment": rv["comment"],
                        "tags": rv_tags,
                        "helpful_count": rv["helpful_count"],
                        "owner_reply": rv["owner_reply"],
                        "owner_replied_at": rv["owner_replied_at"],
                        "photos": rv_photos,
                        "created_at": rv["created_at"],
                    })

                events = [
                    dict(ev) for ev in conn.execute(
                        "SELECT * FROM events WHERE business_id = ? ORDER BY event_date ASC", (b_id,)
                    ).fetchall()
                ]
                biz["photos"] = photos
                biz["reviews"] = reviews
                biz["rating_breakdown"] = breakdown
                biz["events"] = events
                return 200, {"business": biz}, extra_headers

            if method == "PUT":
                if not user:
                    raise APIError(401, "Authentication required.")
                if user["role"] != "admin" and row["owner_id"] != user["id"]:
                    raise APIError(403, "You can only edit businesses you own.")
                data = read_json()
                hours = data.get("hours")
                if hours is not None:
                    hours_json = json.dumps(hours)
                    is_late = compute_is_late_night(hours)
                else:
                    hours_json = row["hours_json"]
                    is_late = row["is_late_night"]

                tags = data.get("tags")
                if tags is not None:
                    if isinstance(tags, str):
                        tags = [t.strip() for t in tags.split(",") if t.strip()]
                    tags_json = json.dumps(tags)
                else:
                    tags_json = row["tags_json"]

                cover_image = (data.get("cover_image") or row["cover_image"]).strip()
                if cover_image.startswith("data:image/"):
                    cover_image = _save_base64_image(cover_image, f"{row['slug']}.png")

                conn.execute(
                    """
                    UPDATE businesses SET
                        name = ?, category = ?, subcategory = ?, description = ?,
                        address = ?, neighborhood = ?, lat = ?, lng = ?, price_tier = ?,
                        phone = ?, email = ?, website = ?, instagram = ?, tiktok = ?, facebook = ?,
                        hours_json = ?, student_discount = ?, student_discount_text = ?,
                        is_late_night = ?, cover_image = ?, tags_json = ?
                    WHERE id = ?
                    """,
                    (
                        (data.get("name") or row["name"]).strip(),
                        (data.get("category") or row["category"]).strip(),
                        (data.get("subcategory") or row["subcategory"]).strip(),
                        (data.get("description") or row["description"]).strip(),
                        (data.get("address") or row["address"]).strip(),
                        (data.get("neighborhood") or row["neighborhood"]).strip(),
                        float(data.get("lat") if data.get("lat") is not None else row["lat"]),
                        float(data.get("lng") if data.get("lng") is not None else row["lng"]),
                        int(data.get("price_tier") or row["price_tier"]),
                        (data.get("phone") if data.get("phone") is not None else row["phone"]).strip(),
                        (data.get("email") if data.get("email") is not None else row["email"]).strip(),
                        (data.get("website") if data.get("website") is not None else row["website"]).strip(),
                        (data.get("instagram") if data.get("instagram") is not None else row["instagram"]).strip(),
                        (data.get("tiktok") if data.get("tiktok") is not None else row["tiktok"]).strip(),
                        (data.get("facebook") if data.get("facebook") is not None else row["facebook"]).strip(),
                        hours_json,
                        1 if data.get("student_discount", row["student_discount"]) else 0,
                        (data.get("student_discount_text") if data.get("student_discount_text") is not None else row["student_discount_text"]).strip(),
                        is_late, cover_image, tags_json, b_id,
                    ),
                )
                conn.commit()
                updated = conn.execute("SELECT * FROM businesses WHERE id = ?", (b_id,)).fetchone()
                return 200, {"business": _enrich_business_row(conn, updated, CAMPUS_CENTER["lat"], CAMPUS_CENTER["lng"], bookmarked_ids)}, extra_headers

        m_admin = re.match(r"^/api/businesses/(\d+)/admin$", path)
        if method == "PATCH" and m_admin:
            if not user:
                raise APIError(401, "Authentication required.")
            b_id = int(m_admin.group(1))
            row = conn.execute("SELECT * FROM businesses WHERE id = ?", (b_id,)).fetchone()
            if not row:
                raise APIError(404, "Business not found.")
            if user["role"] != "admin" and row["owner_id"] != user["id"]:
                raise APIError(403, "Not authorized.")
            data = read_json()
            is_featured = row["is_featured"]
            is_verified = row["is_verified"]
            if "is_featured" in data:
                is_featured = 1 if data["is_featured"] else 0
            if "is_verified" in data:
                if user["role"] != "admin":
                    raise APIError(403, "Only directory admins can verify listings.")
                is_verified = 1 if data["is_verified"] else 0
            conn.execute(
                "UPDATE businesses SET is_featured = ?, is_verified = ? WHERE id = ?",
                (is_featured, is_verified, b_id),
            )
            conn.commit()
            return 200, {"id": b_id, "is_featured": bool(is_featured), "is_verified": bool(is_verified)}, extra_headers

        # --- REVIEWS ---
        m_rev_create = re.match(r"^/api/businesses/(\d+)/reviews$", path)
        if method == "POST" and m_rev_create:
            if not user:
                raise APIError(401, "Please sign in to post a review.")
            b_id = int(m_rev_create.group(1))
            if not conn.execute("SELECT 1 FROM businesses WHERE id = ?", (b_id,)).fetchone():
                raise APIError(404, "Business not found.")
            data = read_json()
            try:
                rating = int(data.get("rating", 0))
            except ValueError:
                rating = 0
            comment = (data.get("comment") or "").strip()
            title = (data.get("title") or "").strip()
            if rating < 1 or rating > 5 or not comment:
                raise APIError(400, "Rating (1–5) and review comment are required.")
            tags = data.get("tags") or []
            if isinstance(tags, str):
                tags = [t.strip() for t in tags.split(",") if t.strip()]

            cur = conn.execute(
                "INSERT INTO reviews (business_id, user_id, rating, title, comment, tags_json) VALUES (?, ?, ?, ?, ?, ?)",
                (b_id, user["id"], rating, title, comment, json.dumps(tags)),
            )
            rev_id = cur.lastrowid

            photos_in = data.get("photos") or []
            saved_photos = []
            for p in photos_in[:4]:
                url = ""
                caption = ""
                if isinstance(p, dict):
                    caption = (p.get("caption") or "Review photo").strip()
                    if p.get("data_url"):
                        url = _save_base64_image(p["data_url"], p.get("filename") or "review.png")
                    elif p.get("url"):
                        url = p["url"]
                elif isinstance(p, str) and p.startswith("data:image/"):
                    url = _save_base64_image(p, "review.png")
                if url:
                    conn.execute(
                        "INSERT INTO review_photos (review_id, url, caption) VALUES (?, ?, ?)",
                        (rev_id, url, caption),
                    )
                    conn.execute(
                        "INSERT INTO business_photos (business_id, url, caption, uploaded_by) VALUES (?, ?, ?, ?)",
                        (b_id, url, caption, user["id"]),
                    )
                    saved_photos.append({"url": url, "caption": caption})
            conn.commit()
            return 201, {
                "review": {
                    "id": rev_id,
                    "business_id": b_id,
                    "user_id": user["id"],
                    "user_name": user["name"],
                    "user_affiliation": user["campus_affiliation"],
                    "rating": rating,
                    "title": title,
                    "comment": comment,
                    "tags": tags,
                    "helpful_count": 0,
                    "owner_reply": "",
                    "owner_replied_at": "",
                    "photos": saved_photos,
                }
            }, extra_headers

        m_rev_reply = re.match(r"^/api/reviews/(\d+)/reply$", path)
        if method == "POST" and m_rev_reply:
            if not user:
                raise APIError(401, "Authentication required.")
            rev_id = int(m_rev_reply.group(1))
            rv = conn.execute(
                """
                SELECT r.id, b.owner_id
                FROM reviews r
                JOIN businesses b ON b.id = r.business_id
                WHERE r.id = ?
                """,
                (rev_id,),
            ).fetchone()
            if not rv:
                raise APIError(404, "Review not found.")
            if user["role"] != "admin" and rv["owner_id"] != user["id"]:
                raise APIError(403, "Only the business owner or admin can reply to this review.")
            data = read_json()
            reply = (data.get("reply") or "").strip()
            if not reply:
                raise APIError(400, "Reply message cannot be empty.")
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            conn.execute(
                "UPDATE reviews SET owner_reply = ?, owner_replied_at = ? WHERE id = ?",
                (reply, now_str, rev_id),
            )
            conn.commit()
            return 200, {"id": rev_id, "owner_reply": reply, "owner_replied_at": now_str}, extra_headers

        m_rev_helpful = re.match(r"^/api/reviews/(\d+)/helpful$", path)
        if method == "POST" and m_rev_helpful:
            rev_id = int(m_rev_helpful.group(1))
            rv = conn.execute("SELECT helpful_count FROM reviews WHERE id = ?", (rev_id,)).fetchone()
            if not rv:
                raise APIError(404, "Review not found.")
            conn.execute("UPDATE reviews SET helpful_count = helpful_count + 1 WHERE id = ?", (rev_id,))
            conn.commit()
            return 200, {"id": rev_id, "helpful_count": rv["helpful_count"] + 1}, extra_headers

        # --- PROMOTIONS ---
        m_promo_create = re.match(r"^/api/businesses/(\d+)/promotions$", path)
        if method == "POST" and m_promo_create:
            if not user:
                raise APIError(401, "Authentication required.")
            b_id = int(m_promo_create.group(1))
            biz = conn.execute("SELECT owner_id FROM businesses WHERE id = ?", (b_id,)).fetchone()
            if not biz:
                raise APIError(404, "Business not found.")
            if user["role"] != "admin" and biz["owner_id"] != user["id"]:
                raise APIError(403, "Only the business owner or admin can post promotions.")
            data = read_json()
            title = (data.get("title") or "").strip()
            details = (data.get("details") or "").strip()
            if not title or not details:
                raise APIError(400, "Promotion title and details are required.")
            cur = conn.execute(
                """
                INSERT INTO promotions (business_id, title, details, promo_code, badge_text, is_student_only, expires_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    b_id, title, details,
                    (data.get("promo_code") or "").strip().upper(),
                    (data.get("badge_text") or "Special Offer").strip(),
                    1 if data.get("is_student_only") else 0,
                    (data.get("expires_at") or "").strip(),
                ),
            )
            conn.commit()
            p_row = conn.execute("SELECT * FROM promotions WHERE id = ?", (cur.lastrowid,)).fetchone()
            return 201, {"promotion": dict(p_row)}, extra_headers

        m_promo_del = re.match(r"^/api/promotions/(\d+)$", path)
        if method == "DELETE" and m_promo_del:
            if not user:
                raise APIError(401, "Authentication required.")
            p_id = int(m_promo_del.group(1))
            row = conn.execute(
                """
                SELECT p.id, b.owner_id
                FROM promotions p
                JOIN businesses b ON b.id = p.business_id
                WHERE p.id = ?
                """,
                (p_id,),
            ).fetchone()
            if not row:
                raise APIError(404, "Promotion not found.")
            if user["role"] != "admin" and row["owner_id"] != user["id"]:
                raise APIError(403, "Not authorized.")
            conn.execute("DELETE FROM promotions WHERE id = ?", (p_id,))
            conn.commit()
            return 200, {"deleted": p_id}, extra_headers

        # --- EVENTS ---
        if method == "GET" and path == "/api/events":
            cat = q_val("category")
            q_text = q_val("q").lower()
            rows = conn.execute(
                """
                SELECT e.*, b.name AS business_name, b.neighborhood
                FROM events e
                LEFT JOIN businesses b ON b.id = e.business_id
                ORDER BY e.event_date ASC, e.start_time ASC
                """
            ).fetchall()
            rsvp_ids = set()
            if user:
                rsvp_ids = {
                    r["event_id"]
                    for r in conn.execute("SELECT event_id FROM event_rsvps WHERE user_id = ?", (user["id"],)).fetchall()
                }
            events = []
            for r in rows:
                if cat and cat != "all" and r["category"] != cat:
                    continue
                if q_text:
                    hay = f"{r['title']} {r['description']} {r['location_name']} {r['student_perk']}".lower()
                    if q_text not in hay:
                        continue
                d = dict(r)
                d["user_rsvped"] = r["id"] in rsvp_ids
                events.append(d)
            return 200, {"events": events}, extra_headers

        if method == "POST" and path == "/api/events":
            if not user:
                raise APIError(401, "Please sign in to post an event.")
            if user["role"] not in ("owner", "admin"):
                raise APIError(403, "Only business owners or admins can publish events.")
            data = read_json()
            title = (data.get("title") or "").strip()
            event_date = (data.get("event_date") or "").strip()
            location_name = (data.get("location_name") or "").strip()
            address = (data.get("address") or "").strip()
            if not title or not event_date or not location_name:
                raise APIError(400, "Event title, date, and location are required.")
            business_id = data.get("business_id")
            if business_id is not None and business_id != "":
                business_id = int(business_id)
            else:
                business_id = None
            cur = conn.execute(
                """
                INSERT INTO events (
                    business_id, title, category, description, event_date,
                    start_time, end_time, location_name, address, student_perk, image_url, created_by
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    business_id, title, (data.get("category") or "community").strip(),
                    (data.get("description") or "").strip(), event_date,
                    (data.get("start_time") or "18:00").strip(),
                    (data.get("end_time") or "21:00").strip(),
                    location_name, address or location_name,
                    (data.get("student_perk") or "").strip(),
                    (data.get("image_url") or "/static/images/arcade.svg").strip(),
                    user["id"],
                ),
            )
            conn.commit()
            ev = conn.execute("SELECT * FROM events WHERE id = ?", (cur.lastrowid,)).fetchone()
            return 201, {"event": dict(ev)}, extra_headers

        m_ev_rsvp = re.match(r"^/api/events/(\d+)/rsvp$", path)
        if method == "POST" and m_ev_rsvp:
            if not user:
                raise APIError(401, "Sign in to RSVP to local events.")
            ev_id = int(m_ev_rsvp.group(1))
            ev = conn.execute("SELECT id, rsvp_count FROM events WHERE id = ?", (ev_id,)).fetchone()
            if not ev:
                raise APIError(404, "Event not found.")
            existing = conn.execute(
                "SELECT 1 FROM event_rsvps WHERE user_id = ? AND event_id = ?", (user["id"], ev_id)
            ).fetchone()
            if existing:
                conn.execute("DELETE FROM event_rsvps WHERE user_id = ? AND event_id = ?", (user["id"], ev_id))
                conn.execute("UPDATE events SET rsvp_count = MAX(0, rsvp_count - 1) WHERE id = ?", (ev_id,))
                rsvped = False
                new_count = max(0, ev["rsvp_count"] - 1)
            else:
                conn.execute("INSERT INTO event_rsvps (user_id, event_id) VALUES (?, ?)", (user["id"], ev_id))
                conn.execute("UPDATE events SET rsvp_count = rsvp_count + 1 WHERE id = ?", (ev_id,))
                rsvped = True
                new_count = ev["rsvp_count"] + 1
            conn.commit()
            return 200, {"event_id": ev_id, "user_rsvped": rsvped, "rsvp_count": new_count}, extra_headers

        m_ev_del = re.match(r"^/api/events/(\d+)$", path)
        if method == "DELETE" and m_ev_del:
            if not user:
                raise APIError(401, "Authentication required.")
            ev_id = int(m_ev_del.group(1))
            ev = conn.execute("SELECT * FROM events WHERE id = ?", (ev_id,)).fetchone()
            if not ev:
                raise APIError(404, "Event not found.")
            if user["role"] != "admin" and ev["created_by"] != user["id"]:
                raise APIError(403, "Not authorized.")
            conn.execute("DELETE FROM events WHERE id = ?", (ev_id,))
            conn.commit()
            return 200, {"deleted": ev_id}, extra_headers

        # --- BOOKMARKS ---
        if method == "GET" and path == "/api/bookmarks":
            if not user:
                return 200, {"businesses": []}, extra_headers
            rows = conn.execute(
                """
                SELECT b.* FROM businesses b
                JOIN bookmarks bm ON bm.business_id = b.id
                WHERE bm.user_id = ?
                ORDER BY bm.created_at DESC
                """,
                (user["id"],),
            ).fetchall()
            items = [_enrich_business_row(conn, r, CAMPUS_CENTER["lat"], CAMPUS_CENTER["lng"], bookmarked_ids) for r in rows]
            return 200, {"businesses": items}, extra_headers

        m_bm = re.match(r"^/api/bookmarks/(\d+)$", path)
        if method == "POST" and m_bm:
            if not user:
                raise APIError(401, "Sign in to save favorite places.")
            b_id = int(m_bm.group(1))
            if not conn.execute("SELECT 1 FROM businesses WHERE id = ?", (b_id,)).fetchone():
                raise APIError(404, "Business not found.")
            if b_id in bookmarked_ids:
                conn.execute("DELETE FROM bookmarks WHERE user_id = ? AND business_id = ?", (user["id"], b_id))
                bookmarked = False
            else:
                conn.execute("INSERT INTO bookmarks (user_id, business_id) VALUES (?, ?)", (user["id"], b_id))
                bookmarked = True
            conn.commit()
            return 200, {"business_id": b_id, "is_bookmarked": bookmarked}, extra_headers

        # --- OWNER / ADMIN DASHBOARD ---
        if method == "GET" and path == "/api/owner/dashboard":
            if not user:
                raise APIError(401, "Sign in to view the Owner & Admin Dashboard.")
            if user["role"] not in ("owner", "admin"):
                raise APIError(403, "Owner or Admin role required.")

            if user["role"] == "admin":
                biz_rows = conn.execute("SELECT * FROM businesses ORDER BY is_verified ASC, is_featured DESC, id DESC").fetchall()
            else:
                biz_rows = conn.execute("SELECT * FROM businesses WHERE owner_id = ? ORDER BY id DESC", (user["id"],)).fetchall()

            businesses = [_enrich_business_row(conn, r, CAMPUS_CENTER["lat"], CAMPUS_CENTER["lng"], bookmarked_ids) for r in biz_rows]
            owned_ids = [b["id"] for b in businesses]

            recent_reviews = []
            if owned_ids:
                placeholders = ",".join("?" * len(owned_ids))
                rev_rows = conn.execute(
                    f"""
                    SELECT r.*, u.name AS user_name, b.name AS business_name
                    FROM reviews r
                    JOIN users u ON u.id = r.user_id
                    JOIN businesses b ON b.id = r.business_id
                    WHERE r.business_id IN ({placeholders})
                    ORDER BY (r.owner_reply = '') DESC, r.id DESC
                    LIMIT 20
                    """,
                    owned_ids,
                ).fetchall()
                recent_reviews = [dict(r) for r in rev_rows]

            total_views = sum(b["view_count"] for b in businesses)
            total_reviews = sum(b["review_count"] for b in businesses)
            rated = [b["avg_rating"] for b in businesses if b["review_count"] > 0]
            overall_avg = round(sum(rated) / len(rated), 1) if rated else 0.0
            pending_replies = sum(1 for r in recent_reviews if not r["owner_reply"])

            return 200, {
                "summary": {
                    "listing_count": len(businesses),
                    "total_views": total_views,
                    "total_reviews": total_reviews,
                    "avg_rating": overall_avg,
                    "pending_replies": pending_replies,
                },
                "businesses": businesses,
                "recent_reviews": recent_reviews,
            }, extra_headers

    raise APIError(404, f"Endpoint not found: {method} {path}")
