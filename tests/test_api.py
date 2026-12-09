import base64
import http.cookiejar
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

# Use an isolated temporary database for tests
TMP_DB = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
TMP_DB.close()
os.environ["LBD_DB_PATH"] = TMP_DB.name

from app import DirectoryRequestHandler  # noqa: E402
from server.db import init_db  # noqa: E402

# Minimal valid 1x1 PNG
TINY_PNG_B64 = (
    "data:image/png;base64,"
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


class LocalDirectoryAPITest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        init_db()
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), DirectoryRequestHandler)
        cls.port = cls.server.server_address[1]
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        try:
            Path(TMP_DB.name).unlink(missing_ok=True)
        except Exception:
            pass

    def make_opener(self):
        cj = http.cookiejar.CookieJar()
        return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))

    def req(self, opener, method, path, body=None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        request = urllib.request.Request(f"{self.base}{path}", data=data, headers=headers, method=method)
        try:
            with opener.open(request) as resp:
                raw = resp.read()
                ct = resp.headers.get("Content-Type", "")
                if "application/json" in ct:
                    return resp.status, json.loads(raw.decode("utf-8"))
                return resp.status, raw
        except urllib.error.HTTPError as err:
            raw = err.read().decode("utf-8")
            return err.code, json.loads(raw)

    def test_static_and_health(self):
        opener = self.make_opener()
        status, html = self.req(opener, "GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"Block &amp; Quad", html)

        status, svg = self.req(opener, "GET", "/static/images/cafe.svg")
        self.assertEqual(status, 200)
        self.assertIn(b"<svg", svg)

        status, health = self.req(opener, "GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertGreaterEqual(health["businesses"], 16)

    def test_filters_and_autocomplete(self):
        opener = self.make_opener()
        status, res = self.req(opener, "GET", "/api/businesses?category=food&late_night=1&student_discount=1&sort=distance")
        self.assertEqual(status, 200)
        self.assertGreaterEqual(res["total"], 3)
        distances = [b["distance_km"] for b in res["businesses"]]
        self.assertEqual(distances, sorted(distances))

        status, sug = self.req(opener, "GET", "/api/search/suggest?q=totaram")
        self.assertEqual(status, 200)
        self.assertTrue(any("Totaram" in s["label"] for s in sug["suggestions"]))

    def test_student_review_photo_bookmark_rsvp(self):
        opener = self.make_opener()
        status, reg = self.req(opener, "POST", "/api/auth/register", {
            "name": "Test Student",
            "email": "student_test@campus.edu",
            "password": "password123",
            "role": "student",
        })
        self.assertEqual(status, 201)
        self.assertEqual(reg["user"]["role"], "student")

        # Post review with photo upload
        status, rev_res = self.req(opener, "POST", "/api/businesses/1/reviews", {
            "rating": 5,
            "title": "Amazing coffee!",
            "comment": "Great outlets and oat latte.",
            "tags": ["Fast Wi-Fi"],
            "photos": [{"filename": "latte.png", "data_url": TINY_PNG_B64}],
        })
        self.assertEqual(status, 201)
        photo_url = rev_res["review"]["photos"][0]["url"]
        self.assertTrue(photo_url.startswith("/uploads/"))

        # Verify uploaded photo is served
        p_status, p_bytes = self.req(opener, "GET", photo_url)
        self.assertEqual(p_status, 200)
        self.assertTrue(p_bytes.startswith(b"\x89PNG"))

        # Clean up uploaded test file
        uploaded_file = Path(__file__).resolve().parent.parent / photo_url.lstrip("/")
        uploaded_file.unlink(missing_ok=True)

        # Bookmark toggle
        status, bm = self.req(opener, "POST", "/api/bookmarks/2")
        self.assertEqual(status, 200)
        self.assertTrue(bm["is_bookmarked"])

        # Event RSVP toggle
        status, rsvp = self.req(opener, "POST", "/api/events/1/rsvp")
        self.assertEqual(status, 200)
        self.assertTrue(rsvp["user_rsvped"])

    def test_owner_and_admin_workflow(self):
        owner = self.make_opener()
        status, login = self.req(owner, "POST", "/api/auth/login", {
            "email": "priya@kovai.local",
            "password": "password123",
        })
        self.assertEqual(status, 200)
        self.assertEqual(login["user"]["role"], "owner")

        # Create business
        status, created = self.req(owner, "POST", "/api/businesses", {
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
        })
        self.assertEqual(status, 201)
        new_id = created["business"]["id"]

        # Owner dashboard
        status, dash = self.req(owner, "GET", "/api/owner/dashboard")
        self.assertEqual(status, 200)
        self.assertGreaterEqual(dash["summary"]["listing_count"], 5)

        # Post promotion
        status, promo = self.req(owner, "POST", f"/api/businesses/{new_id}/promotions", {
            "title": "Study Break Crepe",
            "details": "$2 off Nutella crepes after 9 PM",
            "promo_code": "CREPE2",
        })
        self.assertEqual(status, 201)

        # Admin verifies business
        admin = self.make_opener()
        status, _ = self.req(admin, "POST", "/api/auth/login", {
            "email": "admin@blockandquad.local",
            "password": "password123",
        })
        self.assertEqual(status, 200)
        status, ver = self.req(admin, "PATCH", f"/api/businesses/{new_id}/admin", {
            "is_verified": True,
            "is_featured": True,
        })
        self.assertEqual(status, 200)
        self.assertTrue(ver["is_verified"])
        self.assertTrue(ver["is_featured"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
