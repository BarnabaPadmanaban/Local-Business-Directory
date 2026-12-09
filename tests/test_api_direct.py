import json
import os
import tempfile
import unittest
from pathlib import Path

TMP_DB = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
TMP_DB.close()
os.environ["LBD_DB_PATH"] = TMP_DB.name

from server.api import handle_api_request  # noqa: E402
from server.db import init_db  # noqa: E402

TINY_PNG_B64 = (
    "data:image/png;base64,"
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def extract_cookie(extra_headers):
    for k, v in extra_headers:
        if k.lower() == "set-cookie":
            return v.split(";", 1)[0]
    return ""


class DirectAPITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        init_db()

    @classmethod
    def tearDownClass(cls):
        try:
            Path(TMP_DB.name).unlink(missing_ok=True)
        except Exception:
            pass

    def call(self, method, path, body=None, cookie=""):
        headers = {}
        if cookie:
            headers["Cookie"] = cookie
        raw = json.dumps(body).encode("utf-8") if body is not None else b""
        return handle_api_request(method, path, headers, raw)

    def test_health_config_and_filtering(self):
        st, health, _ = self.call("GET", "/api/health")
        self.assertEqual(st, 200)
        self.assertGreaterEqual(health["businesses"], 16)

        st, cfg, _ = self.call("GET", "/api/config")
        self.assertEqual(st, 200)
        self.assertEqual(len(cfg["categories"]), 5)
        self.assertEqual(len(cfg["hubs"]), 4)

        st, res, _ = self.call("GET", "/api/businesses?category=food&late_night=1&student_discount=1&sort=distance")
        self.assertEqual(st, 200)
        self.assertGreaterEqual(res["total"], 3)
        dists = [b["distance_km"] for b in res["businesses"]]
        self.assertEqual(dists, sorted(dists))

        st, sug, _ = self.call("GET", "/api/search/suggest?q=totaram")
        self.assertEqual(st, 200)
        self.assertTrue(any("Totaram" in s["label"] for s in sug["suggestions"]))

    def test_student_review_photo_bookmark_and_rsvp(self):
        st, reg, hdrs = self.call("POST", "/api/auth/register", {
            "name": "Direct Student",
            "email": "direct_student@campus.edu",
            "password": "password123",
            "role": "student",
        })
        self.assertEqual(st, 201)
        cookie = extract_cookie(hdrs)
        self.assertTrue(cookie.startswith("lbd_session="))

        st, rev, _ = self.call("POST", "/api/businesses/1/reviews", {
            "rating": 5,
            "title": "Top espresso",
            "comment": "Reliable outlets and quiet corner.",
            "tags": ["Wi-Fi", "Study"],
            "photos": [{"filename": "cup.png", "data_url": TINY_PNG_B64}],
        }, cookie=cookie)
        self.assertEqual(st, 201)
        photo_url = rev["review"]["photos"][0]["url"]
        uploaded_file = Path(__file__).resolve().parent.parent / photo_url.lstrip("/")
        self.assertTrue(uploaded_file.is_file())
        uploaded_file.unlink(missing_ok=True)

        st, bm, _ = self.call("POST", "/api/bookmarks/2", {}, cookie=cookie)
        self.assertEqual(st, 200)
        self.assertTrue(bm["is_bookmarked"])

        st, rsvp, _ = self.call("POST", "/api/events/1/rsvp", {}, cookie=cookie)
        self.assertEqual(st, 200)
        self.assertTrue(rsvp["user_rsvped"])

    def test_owner_and_admin_lifecycle(self):
        st, login, hdrs = self.call("POST", "/api/auth/login", {
            "email": "priya@kovai.local",
            "password": "password123",
        })
        self.assertEqual(status := st, 200)
        owner_cookie = extract_cookie(hdrs)

        st, created, _ = self.call("POST", "/api/businesses", {
            "name": "Kovai Filter Coffee Bar",
            "category": "food",
            "subcategory": "Coffee & Snacks",
            "description": "Fresh degree filter coffee near Race Course.",
            "address": "120 Race Course Road, Coimbatore 641018",
            "neighborhood": "Race Course",
            "lat": 11.0020,
            "lng": 76.9760,
            "student_discount": True,
            "student_discount_text": "10% off with College ID",
        }, cookie=owner_cookie)
        self.assertEqual(st, 201)
        new_id = created["business"]["id"]

        st, dash, _ = self.call("GET", "/api/owner/dashboard", cookie=owner_cookie)
        self.assertEqual(st, 200)
        self.assertGreaterEqual(dash["summary"]["listing_count"], 5)

        st, promo, _ = self.call("POST", f"/api/businesses/{new_id}/promotions", {
            "title": "Late-Night Crepe Deal",
            "details": "$2 off after 9 PM",
            "promo_code": "CREPE2",
        }, cookie=owner_cookie)
        self.assertEqual(st, 201)

        st, _, admin_hdrs = self.call("POST", "/api/auth/login", {
            "email": "admin@blockandquad.local",
            "password": "password123",
        })
        self.assertEqual(st, 200)
        admin_cookie = extract_cookie(admin_hdrs)

        st, ver, _ = self.call("PATCH", f"/api/businesses/{new_id}/admin", {
            "is_verified": True,
            "is_featured": True,
        }, cookie=admin_cookie)
        self.assertEqual(st, 200)
        self.assertTrue(ver["is_verified"])
        self.assertTrue(ver["is_featured"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
