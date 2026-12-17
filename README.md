# SafeRoute – Women and Student Safety Route Analyzer

SafeRoute is a full-stack web application built with **Python Flask**, **SQLite**, **Leaflet.js**, **OpenStreetMap**, **Nominatim**, **OSRM**, and **Overpass API**. It helps women and student travelers make informed travel decisions using real route alternatives, nearby emergency facilities, and community-submitted safety reports.

---

## Features

1. **Responsive Homepage & Clean White/Light-Blue UI**
   - Navigation bar with Home, Route Planner, Emergency Facilities, Community Reports, and About sections.
   - Hero banner (*"Your Journey, Your Safety."*), feature cards, and mobile-friendly responsive layout.

2. **User Registration, Login & Protected Access**
   - Secure account registration and login stored in SQLite with salted password hashing (`Werkzeug`).
   - Session management with HTTP-only cookies, CSRF protection (`Flask-WTF`), and login history tracking.
   - Protected user pages (`/report`, `/my-reports`) and role-protected administrator routes (`/admin`, `/api/admin/*`).

3. **Interactive Route Planner (OSRM + Nominatim + Leaflet)**
   - Search starting locations and destinations using OpenStreetMap Nominatim autocomplete, or pick points directly on the map.
   - Use browser GPS (`📍 My Location`) with reverse geocoding.
   - Compare multiple real route alternatives (Driving, Walking, Cycling) with exact distance, estimated duration, road summary, and nearby community safety report counts.
   - Clear error messages when locations cannot be resolved or an external service is unavailable (never displays fake routes).

4. **Nearby Emergency Facilities (OpenStreetMap Overpass API)**
   - Searches real **hospitals** and **police stations** around any chosen location, route midpoint, or GPS position within 1.5 km, 3 km, or 5 km.
   - Distinct map markers (`H` for hospitals, `P` for police stations) with popups displaying name, distance, address, phone, and opening hours when available in OpenStreetMap.
   - Clearly labeled as **Verified OSM Record** to distinguish from unverified community reports.

5. **Community Safety Reports**
   - Authenticated users can report **Poorly Lit Streets**, **Unsafe Locations**, **Harassment / Suspicious Activity**, **Isolated / Deserted Areas**, or **Other Safety Concerns**.
   - Supports optional latitude/longitude via GPS or map click (or automatic geocoding from the location text).
   - Reports appear on the interactive map with category-specific markers and in a filterable, searchable feed.

6. **Admin Dashboard (`/admin`)**
   - Displays total report count, category breakdowns, and registered user count.
   - Search and filter reports by category or moderation status (`active`, `reviewed`, `resolved`).
   - Inspect full report details in a modal, update moderation status, and permanently delete inappropriate or duplicate reports.

---

## Project Structure

```text
SAFEROUTE/
├── app.py                  # Flask app factory, auth, page routes, and JSON APIs
├── db.py                   # SQLite connection helpers and automatic schema setup
├── services.py             # Nominatim, OSRM, and Overpass API integrations
├── requirements.txt        # Python dependencies
├── .env.example            # Example environment configuration
├── templates/
│   ├── base.html           # Shared navbar, flash messages, footer
│   ├── index.html          # Homepage, interactive map, facilities & reports sections
│   ├── login.html          # User login page
│   ├── register.html       # User registration page
│   ├── admin_setup.html    # One-time first-admin setup page
│   ├── report_form.html    # Protected standalone report submission page
│   ├── my_reports.html     # Protected user dashboard & login history
│   ├── admin.html          # Protected Admin Dashboard
│   └── error.html          # 403 / 404 error page
├── static/
│   ├── style.css           # White & light-blue responsive stylesheet
│   └── script.js           # Leaflet map, autocomplete, routing, facilities & reports JS
└── tests/
    └── test_app.py         # Automated unit & integration tests
```

---

## Installation & Setup (Windows)

1. **Navigate to the project folder:**
   ```powershell
   cd C:\Users\ADMIN\Desktop\SAFEROUTE
   ```

2. **(Recommended) Create and activate a virtual environment:**
   ```powershell
   py -m venv .venv
   .venv\Scripts\Activate.ps1
   ```

3. **Install required Python packages:**
   ```powershell
   py -m pip install -r requirements.txt
   ```

4. **Configure environment variables (optional but recommended):**
   Copy `.env.example` to `.env` and set a strong `FLASK_SECRET_KEY`:
   ```powershell
   Copy-Item .env.example .env
   ```
   > If you skip creating `.env`, SafeRoute automatically generates and stores a local random key in `.secret_key` (outside source code) on first startup.

---

## Running the Application

Start the Flask server on Windows with:

```powershell
py app.py
```

*(If `py` is unavailable in your PATH, run `python app.py`.)*

Open your browser and visit:
- **Homepage & Interactive Map:** `http://127.0.0.1:5000/`

Database tables (`users`, `login_history`, `report_categories`, `safety_reports`) are created automatically in `saferoute.db` on startup.

---

## Creating the First Administrator Account

No admin credentials are hardcoded in the source code. Choose any of the three methods below:

1. **First-Time Web Setup (Easiest):**
   When no admin account exists yet, visit `http://127.0.0.1:5000/admin-setup` (also linked as **Admin Setup** in the top navigation bar) to create the initial administrator account. This page automatically locks once an admin exists.
2. **Environment Variables (`.env`):**
   Set `SAFEROUTE_ADMIN_USERNAME`, `SAFEROUTE_ADMIN_EMAIL`, and `SAFEROUTE_ADMIN_PASSWORD` in `.env` before starting `py app.py`.
3. **Interactive CLI:**
   ```powershell
   py app.py init-admin
   ```

---

## External Services & API Notes

SafeRoute uses free, public OpenStreetMap ecosystem services and does **not** require paid API keys:

| Capability | Service | Endpoint Configurable via `.env` |
|---|---|---|
| Map Tiles | OpenStreetMap | Client-side Leaflet layer |
| Location Search & Reverse Geocoding | OpenStreetMap Nominatim | `NOMINATIM_BASE_URL` |
| Route Calculation (Driving) | OSRM Public API | `OSRM_BASE_URL` |
| Route Calculation (Walking / Cycling) | OpenStreetMap DE OSRM | `OSRM_FOOT_URL`, `OSRM_BIKE_URL` |
| Hospitals & Police Stations | OpenStreetMap Overpass API | `OVERPASS_URLS` |

- **Internet Requirement:** Live map tiles, address search, routing, and emergency facility queries require internet access to reach OpenStreetMap, Nominatim, OSRM, and Overpass servers.
- **Browser GPS Permission:** Clicking *"My Location"* or *"Near My GPS"* prompts the browser for geolocation permission (works on `127.0.0.1` / `localhost` or HTTPS).

---

## Running Automated Tests

```powershell
py -m unittest discover -s tests -v
```

