# Block & Quad — Coimbatore Local Business Directory

A full-stack local business directory web application featuring **real Coimbatore businesses** across R.S. Puram, Race Course, Gandhipuram, Peelamedu, Saibaba Colony, and Town Hall, powered by **Python 3**, **SQLite**, **REST APIs**, **Leaflet (OpenStreetMap)**, **HTML5**, **CSS3**, and **Vanilla JavaScript**.

## Key Features

- **16 Real Coimbatore Local Businesses**: Verified profiles for Sree Annapoorna, Café Totaram, That's Y Food, Haribhavanam, Rolling Dough Café, Café Blanca, Crossword Bookstore (Brookefields), Vijaya Book House (Town Hall), Meena Cycle Mart (Track & Trail), Galaxy Computer Land, Add Ons Computer, Decathlon Nava India, SPI The Cinemas, Fun Cinemas (Cinepolis), MyBranch Coworking, and Innovspace Coworking.
- **Interactive Leaflet Map**: OpenStreetMap-backed Leaflet map with color-coded category pins, rating badges, hover tooltips, `1 km` and `3 km` distance rings, pan/zoom/fit-bounds controls, and live Haversine distance + walking-time calculations from **PSG Tech (Peelamedu)**, **Gandhipuram Central**, **R.S. Puram**, **Race Course Road**, or the user's browser GPS.
- **Advanced Multi-Facet Filtering**: Filter by category (`Food & Cafes`, `Repair & Services`, `Retail & Books`, `Entertainment`, `Study & Coworking`), INR price tiers (`₹`, `₹₹`, `₹₹₹`), minimum rating, distance radius (`1–10 km`), `Open Now`, `Late-Night`, `Student Discount`, and `Verified`, plus sorting.
- **Instant Search & Autocomplete**: Keyboard-navigable suggestion dropdown across businesses, categories, tags, student perks, and community events.
- **User Reviews with Photo Uploads**: Authenticated users can submit star ratings, tags, written reviews, and upload photos (`/uploads/`), upvote helpful reviews, and view verified Owner replies.
- **Owner & Admin Dashboard**: Business owners can create/edit listings, publish promotional offers/codes, toggle featured spotlight status, view profile analytics, and reply to customer reviews. Admins can verify listings across the directory.
- **Community Event Calendar**: Local Coimbatore happenings with category filters, student perks, and live RSVP toggling.

## Quick Start

```bash
python app.py
```

Open `http://127.0.0.1:8000` in your browser.

## Demo Accounts (Password: `password123`)

| Role | Email | Capabilities |
| :--- | :--- | :--- |
| **Student** | `karthik@psgtech.edu.in` | Reviews, photo uploads, bookmarks, event RSVPs |
| **Business Owner** | `priya@kovai.local` | Edit owned listings, reply to reviews, post promos & events |
| **Admin Coordinator** | `admin@blockandquad.local` | Verify & feature any business, moderate listings & events |
