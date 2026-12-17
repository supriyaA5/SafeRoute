"""External OpenStreetMap, Nominatim, OSRM, and Overpass API integrations for SafeRoute."""

import math
import os
import time
import requests

USER_AGENT = os.environ.get(
    "SAFEROUTE_USER_AGENT",
    "SafeRouteSafetyPlanner/1.0 (https://github.com/saferoute-app; local-dev)",
)

NOMINATIM_BASE_URL = os.environ.get(
    "NOMINATIM_BASE_URL", "https://nominatim.openstreetmap.org"
).rstrip("/")

OSRM_DRIVING_URL = os.environ.get(
    "OSRM_BASE_URL", "https://router.project-osrm.org"
).rstrip("/")

OSRM_FOOT_URL = os.environ.get(
    "OSRM_FOOT_URL", "https://routing.openstreetmap.de/routed-foot"
).rstrip("/")

OSRM_BIKE_URL = os.environ.get(
    "OSRM_BIKE_URL", "https://routing.openstreetmap.de/routed-bike"
).rstrip("/")

OVERPASS_URLS = [
    url.strip()
    for url in os.environ.get(
        "OVERPASS_URLS",
        "https://overpass-api.de/api/interpreter,https://overpass.kumi.systems/api/interpreter",
    ).split(",")
    if url.strip()
]

REQUEST_TIMEOUT = float(os.environ.get("SAFEROUTE_API_TIMEOUT", "12"))
CACHE_TTL_SECONDS = 300
_CACHE = {}


class ExternalServiceError(Exception):
    """Raised when an upstream map, geocoding, or routing service fails."""

    def __init__(self, message, status_code=503):
        super().__init__(message)
        self.status_code = status_code


def _cache_get(key):
    entry = _CACHE.get(key)
    if not entry:
        return None
    expires_at, value = entry
    if time.monotonic() > expires_at:
        _CACHE.pop(key, None)
        return None
    return value


def _cache_set(key, value):
    if len(_CACHE) > 256:
        _CACHE.clear()
    _CACHE[key] = (time.monotonic() + CACHE_TTL_SECONDS, value)


def haversine_meters(lat1, lon1, lat2, lon2):
    """Compute great-circle distance in meters between two WGS84 coordinates."""
    radius_m = 6371000.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)
    a = (
        math.sin(d_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2.0) ** 2
    )
    return 2.0 * radius_m * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def format_distance(meters):
    """Format meters cleanly for UI display."""
    if meters < 1000:
        return f"{int(round(meters))} m"
    return f"{meters / 1000.0:.2f} km"


def format_duration(seconds):
    """Format duration in seconds to human-readable minutes/hours."""
    total_minutes = max(1, int(round(seconds / 60.0)))
    hours, minutes = divmod(total_minutes, 60)
    if hours > 0:
        return f"{hours} hr {minutes} min" if minutes else f"{hours} hr"
    return f"{minutes} min"


def geocode_location(query, limit=5):
    """Search locations using OpenStreetMap Nominatim."""
    cleaned = (query or "").strip()
    if len(cleaned) < 2:
        raise ValueError("Please enter at least 2 characters for a location search.")

    cache_key = ("geocode", cleaned.lower(), limit)
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached

    try:
        response = requests.get(
            f"{NOMINATIM_BASE_URL}/search",
            params={
                "q": cleaned,
                "format": "jsonv2",
                "limit": limit,
                "addressdetails": 1,
            },
            headers={"User-Agent": USER_AGENT, "Accept-Language": "en"},
            timeout=REQUEST_TIMEOUT,
        )
    except requests.RequestException as exc:
        raise ExternalServiceError(
            "Location search service (OpenStreetMap Nominatim) is currently unreachable. "
            "Please check your internet connection or try again shortly."
        ) from exc

    if response.status_code == 429:
        raise ExternalServiceError(
            "Location search rate limit reached. Please wait a few seconds and try again.",
            status_code=429,
        )
    if not response.ok:
        raise ExternalServiceError(
            f"Location search failed with status {response.status_code}. Please try again."
        )

    try:
        raw_results = response.json()
    except ValueError as exc:
        raise ExternalServiceError("Location search returned an unexpected response.") from exc

    results = []
    for item in raw_results:
        try:
            lat = float(item["lat"])
            lon = float(item["lon"])
        except (KeyError, TypeError, ValueError):
            continue
        results.append(
            {
                "display_name": item.get("display_name", cleaned),
                "lat": lat,
                "lon": lon,
                "type": item.get("type", ""),
                "category": item.get("category", ""),
            }
        )

    _cache_set(cache_key, results)
    return results


def reverse_geocode(lat, lon):
    """Resolve coordinates to a human-readable address using Nominatim."""
    cache_key = ("reverse", round(lat, 5), round(lon, 5))
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached

    try:
        response = requests.get(
            f"{NOMINATIM_BASE_URL}/reverse",
            params={"lat": lat, "lon": lon, "format": "jsonv2"},
            headers={"User-Agent": USER_AGENT, "Accept-Language": "en"},
            timeout=REQUEST_TIMEOUT,
        )
    except requests.RequestException as exc:
        raise ExternalServiceError(
            "Reverse geocoding service is currently unreachable."
        ) from exc

    if not response.ok:
        raise ExternalServiceError("Unable to resolve address for the selected coordinates.")

    try:
        data = response.json()
    except ValueError as exc:
        raise ExternalServiceError("Reverse geocoding returned invalid data.") from exc

    if "error" in data:
        return {"display_name": f"{lat:.5f}, {lon:.5f}", "lat": lat, "lon": lon}

    result = {
        "display_name": data.get("display_name", f"{lat:.5f}, {lon:.5f}"),
        "lat": lat,
        "lon": lon,
    }
    _cache_set(cache_key, result)
    return result


def _summarize_route_legs(route):
    """Extract concise major street/way names from OSRM route legs."""
    road_names = []
    for leg in route.get("legs", []):
        for step in leg.get("steps", []):
            name = (step.get("name") or "").strip()
            if name and name not in road_names:
                road_names.append(name)
                if len(road_names) >= 4:
                    return " -> ".join(road_names)
        summary = (leg.get("summary") or "").strip()
        if summary and not road_names:
            return summary
    return " -> ".join(road_names) if road_names else "Direct route"


def _count_nearby_reports(route_coords_lon_lat, reports, threshold_meters=300.0):
    """Count community safety reports within threshold_meters of the route polyline."""
    if not route_coords_lon_lat or not reports:
        return 0, []

    # Sample polyline points so long routes remain fast while keeping ~150m spatial resolution
    step = max(1, len(route_coords_lon_lat) // 120)
    sampled = route_coords_lon_lat[::step]
    if route_coords_lon_lat[-1] != sampled[-1]:
        sampled.append(route_coords_lon_lat[-1])

    matched_ids = []
    for report in reports:
        r_lat = report.get("latitude")
        r_lon = report.get("longitude")
        if r_lat is None or r_lon is None:
            continue
        for lon, lat in sampled:
            if haversine_meters(r_lat, r_lon, lat, lon) <= threshold_meters:
                matched_ids.append(report["id"])
                break

    return len(matched_ids), matched_ids


def fetch_routes(start_lat, start_lon, end_lat, end_lon, mode="driving", reports=None):
    """Fetch real route options from OSRM with distance, duration, and geometry."""
    mode_key = (mode or "driving").lower()
    if mode_key == "walking":
        base_url = OSRM_FOOT_URL
        osrm_profile = "driving"  # routed-foot uses /route/v1/driving/ path convention
        mode_label = "Walking"
    elif mode_key == "cycling":
        base_url = OSRM_BIKE_URL
        osrm_profile = "driving"
        mode_label = "Cycling"
    else:
        base_url = OSRM_DRIVING_URL
        osrm_profile = "driving"
        mode_label = "Driving"

    coords_segment = f"{start_lon:.6f},{start_lat:.6f};{end_lon:.6f},{end_lat:.6f}"
    url = f"{base_url}/route/v1/{osrm_profile}/{coords_segment}"

    try:
        response = requests.get(
            url,
            params={
                "alternatives": "3",
                "overview": "full",
                "geometries": "geojson",
                "steps": "true",
            },
            headers={"User-Agent": USER_AGENT},
            timeout=REQUEST_TIMEOUT,
        )
    except requests.RequestException as exc:
        raise ExternalServiceError(
            f"Routing service ({mode_label}) is currently unreachable. "
            "Please try again shortly or switch travel mode."
        ) from exc

    if not response.ok:
        raise ExternalServiceError(
            f"Routing service returned HTTP {response.status_code}. "
            "No route could be calculated right now."
        )

    try:
        payload = response.json()
    except ValueError as exc:
        raise ExternalServiceError("Routing service returned invalid JSON.") from exc

    code = payload.get("code")
    if code != "Ok" or not payload.get("routes"):
        message = payload.get("message") or "No drivable/walkable route was found between these locations."
        raise ExternalServiceError(message, status_code=404)

    routes_out = []
    for idx, route in enumerate(payload["routes"][:3]):
        geometry = route.get("geometry") or {}
        coords = geometry.get("coordinates") or []
        distance_m = float(route.get("distance", 0.0))
        duration_s = float(route.get("duration", 0.0))
        nearby_count, nearby_ids = _count_nearby_reports(coords, reports or [])

        routes_out.append(
            {
                "index": idx,
                "label": f"Route {idx + 1}" + (" (Fastest)" if idx == 0 else " (Alternative)"),
                "mode": mode_label,
                "distance_meters": round(distance_m, 1),
                "distance_text": format_distance(distance_m),
                "duration_seconds": round(duration_s, 1),
                "duration_text": format_duration(duration_s),
                "summary": _summarize_route_legs(route),
                "geometry": geometry,
                "nearby_report_count": nearby_count,
                "nearby_report_ids": nearby_ids,
            }
        )

    return routes_out


def fetch_emergency_facilities(lat, lon, radius_meters=3000):
    """Fetch nearby hospitals and police stations from OpenStreetMap Overpass API."""
    radius = max(500, min(int(radius_meters), 10000))
    cache_key = ("facilities", round(lat, 3), round(lon, 3), radius)
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached

    overpass_query = (
        f"[out:json][timeout:15];"
        f"("
        f'nwr["amenity"="hospital"](around:{radius},{lat:.6f},{lon:.6f});'
        f'nwr["amenity"="police"](around:{radius},{lat:.6f},{lon:.6f});'
        f");"
        f"out center tags;"
    )

    last_error = None
    data = None
    for endpoint in OVERPASS_URLS:
        try:
            response = requests.post(
                endpoint,
                data={"data": overpass_query},
                headers={"User-Agent": USER_AGENT},
                timeout=REQUEST_TIMEOUT + 4,
            )
            if response.status_code == 429:
                last_error = "Overpass rate limit reached."
                continue
            if not response.ok:
                last_error = f"Overpass HTTP {response.status_code}"
                continue
            data = response.json()
            break
        except (requests.RequestException, ValueError) as exc:
            last_error = str(exc)
            continue

    if data is None:
        raise ExternalServiceError(
            "Unable to load nearby emergency facilities from OpenStreetMap Overpass right now. "
            f"Please try again shortly. ({last_error or 'Service unavailable'})"
        )

    seen_keys = set()
    facilities = []
    for element in data.get("elements", []):
        tags = element.get("tags") or {}
        amenity = tags.get("amenity")
        if amenity not in ("hospital", "police"):
            continue

        if "lat" in element and "lon" in element:
            f_lat = float(element["lat"])
            f_lon = float(element["lon"])
        elif "center" in element:
            f_lat = float(element["center"]["lat"])
            f_lon = float(element["center"]["lon"])
        else:
            continue

        name = (tags.get("name") or "").strip()
        if not name:
            name = "Hospital (Unnamed OSM Entry)" if amenity == "hospital" else "Police Station (Unnamed OSM Entry)"

        dedup_key = (amenity, name.lower(), round(f_lat, 4), round(f_lon, 4))
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)

        address_parts = [
            tags.get("addr:housenumber"),
            tags.get("addr:street"),
            tags.get("addr:suburb"),
            tags.get("addr:city"),
        ]
        address = ", ".join(part.strip() for part in address_parts if part and part.strip())
        distance_m = haversine_meters(lat, lon, f_lat, f_lon)

        facilities.append(
            {
                "osm_id": f"{element.get('type', 'node')}/{element.get('id', '')}",
                "facility_type": amenity,
                "type_label": "Hospital" if amenity == "hospital" else "Police Station",
                "name": name,
                "lat": f_lat,
                "lon": f_lon,
                "distance_meters": round(distance_m, 1),
                "distance_text": format_distance(distance_m),
                "address": address or tags.get("addr:full", ""),
                "phone": tags.get("phone") or tags.get("contact:phone") or "",
                "opening_hours": tags.get("opening_hours") or "",
                "emergency": tags.get("emergency") or "",
                "operator": tags.get("operator") or "",
                "source": "OpenStreetMap",
            }
        )

    facilities.sort(key=lambda item: item["distance_meters"])
    _cache_set(cache_key, facilities)
    return facilities

