/* SafeRoute Interactive Map, Route Planner, Emergency Facilities & Community Reports */

(function () {
    "use strict";

    const mapContainer = document.getElementById("map");
    if (!mapContainer || typeof L === "undefined") {
        return;
    }

    const csrfTokenMeta = document.querySelector('meta[name="csrf-token"]');
    const CSRF_TOKEN = csrfTokenMeta ? csrfTokenMeta.getAttribute("content") : "";

    const currentUserEl = document.getElementById("currentUserData");
    const CURRENT_USER = currentUserEl ? JSON.parse(currentUserEl.textContent || "null") : null;

    const initialReportsEl = document.getElementById("initialReportsData");
    let allReports = initialReportsEl ? JSON.parse(initialReportsEl.textContent || "[]") : [];

    // State
    let startPoint = null; // { lat, lon, label }
    let endPoint = null;   // { lat, lon, label }
    let facilitySearchPoint = null;
    let pickMode = null;   // null | "start" | "end" | "report"
    let currentRoutes = [];
    let selectedRouteIdx = 0;
    let facilityMarkersByKey = {};
    let reportMarkersById = {};

    // Initialize Leaflet Map (New Delhi default center; users can search/GPS anywhere)
    const map = L.map("map", { zoomControl: true }).setView([28.6139, 77.2090], 12);

    const osmTiles = L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
        maxZoom: 19,
        attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
    });
    osmTiles.on("tileerror", function () {
        showStatus(
            document.getElementById("routeStatus"),
            "Map tiles could not be loaded from OpenStreetMap. Please check your internet connection.",
            "error"
        );
    });
    osmTiles.addTo(map);

    const routeLayerGroup = L.layerGroup().addTo(map);
    const endpointLayerGroup = L.layerGroup().addTo(map);
    const facilitiesLayerGroup = L.layerGroup().addTo(map);
    const reportsLayerGroup = L.layerGroup().addTo(map);

    // DOM References
    const startInput = document.getElementById("startInput");
    const endInput = document.getElementById("endInput");
    const startSuggestions = document.getElementById("startSuggestions");
    const endSuggestions = document.getElementById("endSuggestions");
    const startCoordsHint = document.getElementById("startCoordsHint");
    const endCoordsHint = document.getElementById("endCoordsHint");
    const travelModeSelect = document.getElementById("travelMode");
    const routeForm = document.getElementById("routePlannerForm");
    const routeStatus = document.getElementById("routeStatus");
    const routeList = document.getElementById("routeList");
    const clearRouteBtn = document.getElementById("clearRouteBtn");
    const useGpsStartBtn = document.getElementById("useGpsStartBtn");
    const pickStartMapBtn = document.getElementById("pickStartMapBtn");
    const pickEndMapBtn = document.getElementById("pickEndMapBtn");
    const mapPickBanner = document.getElementById("mapPickBanner");
    const toggleFacilitiesLayer = document.getElementById("toggleFacilitiesLayer");
    const toggleReportsLayer = document.getElementById("toggleReportsLayer");

    const facilityLocationInput = document.getElementById("facilityLocationInput");
    const facilitySuggestions = document.getElementById("facilitySuggestions");
    const facilityRadiusSelect = document.getElementById("facilityRadius");
    const findFacilitiesBtn = document.getElementById("findFacilitiesBtn");
    const facilitiesNearGpsBtn = document.getElementById("facilitiesNearGpsBtn");
    const facilityStatus = document.getElementById("facilityStatus");
    const facilitiesList = document.getElementById("facilitiesList");

    const reportForm = document.getElementById("communityReportForm");
    const reportLocationInput = document.getElementById("reportLocation");
    const reportCategorySelect = document.getElementById("reportCategory");
    const reportLatInput = document.getElementById("reportLat");
    const reportLonInput = document.getElementById("reportLon");
    const reportDescInput = document.getElementById("reportDescription");
    const reportFormStatus = document.getElementById("reportFormStatus");
    const reportUseGpsBtn = document.getElementById("reportUseGpsBtn");
    const reportPickMapBtn = document.getElementById("reportPickMapBtn");
    const reportFilterCategory = document.getElementById("reportFilterCategory");
    const reportSearchInput = document.getElementById("reportSearchInput");
    const communityReportsList = document.getElementById("communityReportsList");
    const reportsTotalCount = document.getElementById("reportsTotalCount");

    function escapeHtml(value) {
        return String(value == null ? "" : value)
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;")
            .replace(/'/g, "&#39;");
    }

    function showStatus(el, message, type) {
        if (!el) return;
        if (!message) {
            el.className = "status-banner hidden";
            el.textContent = "";
            return;
        }
        el.textContent = message;
        el.className = "status-banner " + (type || "info");
    }

    function createDivIcon(symbol, bgColor) {
        return L.divIcon({
            className: "sr-div-icon",
            html: '<div class="sr-marker" style="background:' + bgColor + ';">' + symbol + "</div>",
            iconSize: [30, 30],
            iconAnchor: [15, 15],
            popupAnchor: [0, -14]
        });
    }

    const CATEGORY_SYMBOLS = {
        poorly_lit: "💡",
        unsafe_location: "⚠️",
        harassment_concern: "🚨",
        isolated_area: "🌙",
        other: "📌"
    };

    function setPickMode(mode) {
        pickMode = mode;
        if (!mapPickBanner) return;
        if (!mode) {
            mapPickBanner.classList.add("hidden");
            mapPickBanner.textContent = "";
            mapContainer.style.cursor = "";
            return;
        }
        const labels = {
            start: "Click anywhere on the map to set your Starting Location.",
            end: "Click anywhere on the map to set your Destination.",
            report: "Click anywhere on the map to set the Safety Report coordinates."
        };
        mapPickBanner.textContent = labels[mode] + " (Click again to cancel)";
        mapPickBanner.classList.remove("hidden");
        mapContainer.style.cursor = "crosshair";
        mapContainer.scrollIntoView({ behavior: "smooth", block: "center" });
    }

    async function fetchJson(url, options) {
        const res = await fetch(url, options);
        let data = {};
        try {
            data = await res.json();
        } catch (_) {
            data = {};
        }
        if (!res.ok) {
            throw new Error(data.error || ("Request failed with status " + res.status));
        }
        return data;
    }

    function renderEndpointMarkers() {
        endpointLayerGroup.clearLayers();
        if (startPoint) {
            L.marker([startPoint.lat, startPoint.lon], {
                icon: createDivIcon("S", "#16a34a")
            })
                .bindPopup(
                    "<strong>Starting Location</strong><br>" +
                    escapeHtml(startPoint.label || (startPoint.lat.toFixed(5) + ", " + startPoint.lon.toFixed(5)))
                )
                .addTo(endpointLayerGroup);
        }
        if (endPoint) {
            L.marker([endPoint.lat, endPoint.lon], {
                icon: createDivIcon("D", "#dc2626")
            })
                .bindPopup(
                    "<strong>Destination</strong><br>" +
                    escapeHtml(endPoint.label || (endPoint.lat.toFixed(5) + ", " + endPoint.lon.toFixed(5)))
                )
                .addTo(endpointLayerGroup);
        }
    }

    function setStartPoint(lat, lon, label) {
        startPoint = { lat: Number(lat), lon: Number(lon), label: label };
        startInput.value = label;
        startCoordsHint.textContent = "Selected: " + startPoint.lat.toFixed(5) + ", " + startPoint.lon.toFixed(5);
        renderEndpointMarkers();
    }

    function setEndPoint(lat, lon, label) {
        endPoint = { lat: Number(lat), lon: Number(lon), label: label };
        endInput.value = label;
        endCoordsHint.textContent = "Selected: " + endPoint.lat.toFixed(5) + ", " + endPoint.lon.toFixed(5);
        renderEndpointMarkers();
    }

    // Autocomplete wiring
    function wireAutocomplete(inputEl, listEl, onSelect) {
        if (!inputEl || !listEl) return;
        let timer = null;

        inputEl.addEventListener("input", function () {
            const q = inputEl.value.trim();
            if (inputEl === startInput) {
                startPoint = null;
                startCoordsHint.textContent = "Type to search or pick on map.";
            } else if (inputEl === endInput) {
                endPoint = null;
                endCoordsHint.textContent = "Type to search or pick on map.";
            } else if (inputEl === facilityLocationInput) {
                facilitySearchPoint = null;
            }

            clearTimeout(timer);
            if (q.length < 3) {
                listEl.classList.remove("open");
                listEl.innerHTML = "";
                return;
            }

            timer = setTimeout(async function () {
                try {
                    const data = await fetchJson("/api/geocode?q=" + encodeURIComponent(q) + "&limit=5");
                    listEl.innerHTML = "";
                    if (!data.results || data.results.length === 0) {
                        const empty = document.createElement("div");
                        empty.className = "suggestion-item muted-text";
                        empty.textContent = "No matching locations found.";
                        listEl.appendChild(empty);
                        listEl.classList.add("open");
                        return;
                    }
                    data.results.forEach(function (item) {
                        const div = document.createElement("div");
                        div.className = "suggestion-item";
                        div.textContent = item.display_name;
                        div.addEventListener("click", function () {
                            listEl.classList.remove("open");
                            listEl.innerHTML = "";
                            onSelect(item);
                        });
                        listEl.appendChild(div);
                    });
                    listEl.classList.add("open");
                } catch (_) {
                    listEl.classList.remove("open");
                }
            }, 350);
        });

        document.addEventListener("click", function (event) {
            if (!listEl.contains(event.target) && event.target !== inputEl) {
                listEl.classList.remove("open");
            }
        });
    }

    wireAutocomplete(startInput, startSuggestions, function (item) {
        setStartPoint(item.lat, item.lon, item.display_name);
        map.setView([item.lat, item.lon], 14);
    });

    wireAutocomplete(endInput, endSuggestions, function (item) {
        setEndPoint(item.lat, item.lon, item.display_name);
        map.setView([item.lat, item.lon], 14);
    });

    wireAutocomplete(facilityLocationInput, facilitySuggestions, function (item) {
        facilitySearchPoint = { lat: item.lat, lon: item.lon, label: item.display_name };
        facilityLocationInput.value = item.display_name;
    });

    // Map Click Handler for Picking Points
    map.on("click", async function (event) {
        if (!pickMode) return;
        const mode = pickMode;
        setPickMode(null);

        const lat = event.latlng.lat;
        const lon = event.latlng.lng;
        let label = lat.toFixed(5) + ", " + lon.toFixed(5);

        try {
            const rev = await fetchJson("/api/reverse-geocode?lat=" + lat + "&lon=" + lon);
            if (rev && rev.display_name) {
                label = rev.display_name;
            }
        } catch (_) {
            // Fall back to coordinate string if reverse geocode fails
        }

        if (mode === "start") {
            setStartPoint(lat, lon, label);
        } else if (mode === "end") {
            setEndPoint(lat, lon, label);
        } else if (mode === "report") {
            if (reportLatInput) reportLatInput.value = lat.toFixed(6);
            if (reportLonInput) reportLonInput.value = lon.toFixed(6);
            if (reportLocationInput && !reportLocationInput.value.trim()) {
                reportLocationInput.value = label;
            }
            const reportsSection = document.getElementById("reports");
            if (reportsSection) {
                reportsSection.scrollIntoView({ behavior: "smooth" });
            }
        }
    });

    if (pickStartMapBtn) {
        pickStartMapBtn.addEventListener("click", function () {
            setPickMode(pickMode === "start" ? null : "start");
        });
    }

    if (pickEndMapBtn) {
        pickEndMapBtn.addEventListener("click", function () {
            setPickMode(pickMode === "end" ? null : "end");
        });
    }

    if (reportPickMapBtn) {
        reportPickMapBtn.addEventListener("click", function () {
            setPickMode(pickMode === "report" ? null : "report");
        });
    }

    // Browser GPS Helper
    function requestGpsPosition(onSuccess, buttonEl, statusEl) {
        if (!navigator.geolocation) {
            showStatus(statusEl, "Geolocation is not supported by your browser.", "error");
            return;
        }
        const originalText = buttonEl.textContent;
        buttonEl.disabled = true;
        buttonEl.textContent = "Locating...";

        navigator.geolocation.getCurrentPosition(
            async function (pos) {
                const lat = pos.coords.latitude;
                const lon = pos.coords.longitude;
                let label = lat.toFixed(5) + ", " + lon.toFixed(5);
                try {
                    const rev = await fetchJson("/api/reverse-geocode?lat=" + lat + "&lon=" + lon);
                    if (rev && rev.display_name) {
                        label = rev.display_name;
                    }
                } catch (_) { }
                buttonEl.disabled = false;
                buttonEl.textContent = originalText;
                onSuccess(lat, lon, label);
            },
            function (err) {
                buttonEl.disabled = false;
                buttonEl.textContent = originalText;
                const msg =
                    err.code === 1
                        ? "Location permission denied. Please allow location access or enter an address manually."
                        : "Unable to determine your GPS location right now.";
                showStatus(statusEl, msg, "error");
            },
            { enableHighAccuracy: true, timeout: 10000 }
        );
    }

    if (useGpsStartBtn) {
        useGpsStartBtn.addEventListener("click", function () {
            showStatus(routeStatus, "", "");
            requestGpsPosition(
                function (lat, lon, label) {
                    setStartPoint(lat, lon, label);
                    map.setView([lat, lon], 15);
                },
                useGpsStartBtn,
                routeStatus
            );
        });
    }

    if (facilitiesNearGpsBtn) {
        facilitiesNearGpsBtn.addEventListener("click", function () {
            showStatus(facilityStatus, "", "");
            requestGpsPosition(
                function (lat, lon, label) {
                    facilitySearchPoint = { lat: lat, lon: lon, label: label };
                    facilityLocationInput.value = label;
                    loadFacilities(lat, lon);
                },
                facilitiesNearGpsBtn,
                facilityStatus
            );
        });
    }

    if (reportUseGpsBtn) {
        reportUseGpsBtn.addEventListener("click", function () {
            showStatus(reportFormStatus, "", "");
            requestGpsPosition(
                function (lat, lon, label) {
                    reportLatInput.value = lat.toFixed(6);
                    reportLonInput.value = lon.toFixed(6);
                    if (!reportLocationInput.value.trim()) {
                        reportLocationInput.value = label;
                    }
                },
                reportUseGpsBtn,
                reportFormStatus
            );
        });
    }

    // Route Rendering & Selection
    function drawRoutesOnMap() {
        routeLayerGroup.clearLayers();
        if (!currentRoutes.length) return;

        let selectedLayer = null;

        // Draw non-selected routes first so selected route stays on top
        currentRoutes.forEach(function (route, idx) {
            if (idx === selectedRouteIdx) return;
            const layer = L.geoJSON(route.geometry, {
                style: {
                    color: "#64748b",
                    weight: 4,
                    opacity: 0.7,
                    dashArray: "6, 6"
                }
            }).addTo(routeLayerGroup);

            layer.bindPopup(
                "<strong>" + escapeHtml(route.label) + "</strong><br>" +
                escapeHtml(route.distance_text) + " · " + escapeHtml(route.duration_text)
            );
            layer.on("click", function () {
                selectRoute(idx);
            });
        });

        const activeRoute = currentRoutes[selectedRouteIdx];
        if (activeRoute) {
            selectedLayer = L.geoJSON(activeRoute.geometry, {
                style: {
                    color: "#24478c",
                    weight: 6,
                    opacity: 0.92
                }
            }).addTo(routeLayerGroup);

            selectedLayer.bindPopup(
                "<strong>" + escapeHtml(activeRoute.label) + "</strong><br>" +
                escapeHtml(activeRoute.distance_text) + " · " + escapeHtml(activeRoute.duration_text) + "<br>" +
                "<em>" + escapeHtml(activeRoute.summary) + "</em>"
            );
        }

        if (selectedLayer) {
            const bounds = selectedLayer.getBounds();
            if (bounds.isValid()) {
                map.fitBounds(bounds, { padding: [36, 36] });
            }
        }
    }

    function renderRouteList() {
        routeList.innerHTML = "";
        if (!currentRoutes.length) {
            routeList.innerHTML =
                '<p class="muted-text">Enter a start and destination above, then click <strong>Search Route</strong> to view available routes.</p>';
            return;
        }

        currentRoutes.forEach(function (route, idx) {
            const card = document.createElement("div");
            card.className = "route-card" + (idx === selectedRouteIdx ? " active" : "");
            card.setAttribute("tabindex", "0");
            card.setAttribute("role", "button");

            const reportBadgeClass =
                route.nearby_report_count > 0 ? "route-report-note" : "route-report-note clear";
            const reportText =
                route.nearby_report_count > 0
                    ? route.nearby_report_count + " community-reported concern(s) within 300m"
                    : "No community reports within 300m";

            card.innerHTML =
                '<div class="route-card-top">' +
                '<span class="route-title">' + escapeHtml(route.label) + "</span>" +
                '<span class="route-metrics">' + escapeHtml(route.distance_text) + " · " + escapeHtml(route.duration_text) + "</span>" +
                "</div>" +
                '<div class="route-summary">Via: ' + escapeHtml(route.summary) + " (" + escapeHtml(route.mode) + ")</div>" +
                '<span class="' + reportBadgeClass + '">' + escapeHtml(reportText) + "</span>";

            card.addEventListener("click", function () {
                selectRoute(idx);
            });
            card.addEventListener("keydown", function (e) {
                if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    selectRoute(idx);
                }
            });

            routeList.appendChild(card);
        });
    }

    function selectRoute(idx) {
        selectedRouteIdx = idx;
        renderRouteList();
        drawRoutesOnMap();
    }

    async function resolveTextIfNeeded(point, text, fieldLabel) {
        if (point) return point;
        const cleaned = (text || "").trim();
        if (!cleaned) {
            throw new Error("Please enter a " + fieldLabel + ".");
        }
        const data = await fetchJson("/api/geocode?q=" + encodeURIComponent(cleaned) + "&limit=1");
        if (!data.results || !data.results.length) {
            throw new Error('Could not find "' + cleaned + '". Please refine the ' + fieldLabel + " or pick it on the map.");
        }
        const first = data.results[0];
        return { lat: first.lat, lon: first.lon, label: first.display_name };
    }

    if (routeForm) {
        routeForm.addEventListener("submit", async function (event) {
            event.preventDefault();
            showStatus(routeStatus, "Searching for real routes...", "info");
            const btn = document.getElementById("searchRouteBtn");
            btn.disabled = true;

            try {
                const resolvedStart = await resolveTextIfNeeded(startPoint, startInput.value, "starting location");
                setStartPoint(resolvedStart.lat, resolvedStart.lon, resolvedStart.label);

                const resolvedEnd = await resolveTextIfNeeded(endPoint, endInput.value, "destination");
                setEndPoint(resolvedEnd.lat, resolvedEnd.lon, resolvedEnd.label);

                const mode = travelModeSelect.value;
                const params = new URLSearchParams({
                    start_lat: resolvedStart.lat,
                    start_lon: resolvedStart.lon,
                    end_lat: resolvedEnd.lat,
                    end_lon: resolvedEnd.lon,
                    mode: mode
                });

                const data = await fetchJson("/api/routes?" + params.toString());
                currentRoutes = data.routes || [];
                selectedRouteIdx = 0;

                if (!currentRoutes.length) {
                    showStatus(routeStatus, "No route was returned between these two locations.", "error");
                    renderRouteList();
                    routeLayerGroup.clearLayers();
                    return;
                }

                showStatus(
                    routeStatus,
                    "Found " + currentRoutes.length + " route option(s). Click a route card to highlight it on the map.",
                    "success"
                );
                renderRouteList();
                drawRoutesOnMap();

                // Load emergency facilities around the midpoint of start & destination
                const midLat = (resolvedStart.lat + resolvedEnd.lat) / 2;
                const midLon = (resolvedStart.lon + resolvedEnd.lon) / 2;
                loadFacilities(midLat, midLon);
            } catch (err) {
                currentRoutes = [];
                renderRouteList();
                routeLayerGroup.clearLayers();
                showStatus(routeStatus, err.message || "Unable to fetch routes.", "error");
            } finally {
                btn.disabled = false;
            }
        });
    }

    if (clearRouteBtn) {
        clearRouteBtn.addEventListener("click", function () {
            startPoint = null;
            endPoint = null;
            currentRoutes = [];
            startInput.value = "";
            endInput.value = "";
            startCoordsHint.textContent = "No start point selected yet.";
            endCoordsHint.textContent = "No destination selected yet.";
            routeLayerGroup.clearLayers();
            endpointLayerGroup.clearLayers();
            renderRouteList();
            showStatus(routeStatus, "", "");
        });
    }

    // Emergency Facilities Loader
    async function loadFacilities(lat, lon) {
        const radius = facilityRadiusSelect ? facilityRadiusSelect.value : "3000";
        showStatus(facilityStatus, "Loading nearby hospitals and police stations from OpenStreetMap...", "info");
        facilitiesLayerGroup.clearLayers();
        facilityMarkersByKey = {};

        try {
            const params = new URLSearchParams({ lat: lat, lon: lon, radius: radius });
            const data = await fetchJson("/api/facilities?" + params.toString());
            const facilities = data.facilities || [];

            if (!facilities.length) {
                showStatus(
                    facilityStatus,
                    "No hospitals or police stations were found in OpenStreetMap within this radius. Try increasing the radius.",
                    "info"
                );
                facilitiesList.innerHTML =
                    '<p class="muted-text center-text">No hospitals or police stations found within ' +
                    escapeHtml((Number(radius) / 1000).toFixed(1)) +
                    " km of the selected point.</p>";
                return;
            }

            const hospitalCount = facilities.filter((f) => f.facility_type === "hospital").length;
            const policeCount = facilities.filter((f) => f.facility_type === "police").length;

            showStatus(
                facilityStatus,
                "Loaded " + hospitalCount + " hospital(s) and " + policeCount + " police station(s) from OpenStreetMap.",
                "success"
            );

            facilitiesList.innerHTML = "";
            facilities.forEach(function (fac) {
                const isHospital = fac.facility_type === "hospital";
                const marker = L.marker([fac.lat, fac.lon], {
                    icon: createDivIcon(isHospital ? "H" : "P", isHospital ? "#0284c7" : "#1d4ed8")
                });

                const popupLines = [
                    "<strong>" + (isHospital ? "🏥 " : "🚓 ") + escapeHtml(fac.name) + "</strong>",
                    "<span>Type: " + escapeHtml(fac.type_label) + " · " + escapeHtml(fac.distance_text) + " away</span>"
                ];
                if (fac.address) popupLines.push("<span>Address: " + escapeHtml(fac.address) + "</span>");
                if (fac.phone) popupLines.push("<span>Phone: " + escapeHtml(fac.phone) + "</span>");
                if (fac.opening_hours) popupLines.push("<span>Hours: " + escapeHtml(fac.opening_hours) + "</span>");
                popupLines.push('<small style="color:#0369a1;">Verified OSM Record</small>');

                marker.bindPopup(popupLines.join("<br>"));
                marker.addTo(facilitiesLayerGroup);
                facilityMarkersByKey[fac.osm_id] = marker;

                const card = document.createElement("div");
                card.className = "facility-card";
                card.innerHTML =
                    "<div>" +
                    '<div class="facility-header">' +
                    "<strong>" + escapeHtml(fac.name) + "</strong>" +
                    '<span class="facility-type-tag ' +
                    (isHospital ? "facility-type-hospital" : "facility-type-police") +
                    '">' +
                    (isHospital ? "🏥 Hospital" : "🚓 Police") +
                    "</span>" +
                    "</div>" +
                    '<p class="facility-meta">Distance: ' + escapeHtml(fac.distance_text) + "</p>" +
                    (fac.address ? '<p class="facility-meta">Address: ' + escapeHtml(fac.address) + "</p>" : "") +
                    (fac.phone ? '<p class="facility-meta">Phone: ' + escapeHtml(fac.phone) + "</p>" : "") +
                    (fac.opening_hours ? '<p class="facility-meta">Hours: ' + escapeHtml(fac.opening_hours) + "</p>" : "") +
                    "</div>" +
                    '<button type="button" class="btn btn-outline btn-xs show-fac-btn">Show on Map</button>';

                card.querySelector(".show-fac-btn").addEventListener("click", function () {
                    if (toggleFacilitiesLayer && !toggleFacilitiesLayer.checked) {
                        toggleFacilitiesLayer.checked = true;
                        map.addLayer(facilitiesLayerGroup);
                    }
                    mapContainer.scrollIntoView({ behavior: "smooth", block: "center" });
                    map.setView([fac.lat, fac.lon], 16);
                    marker.openPopup();
                });

                facilitiesList.appendChild(card);
            });
        } catch (err) {
            showStatus(facilityStatus, err.message || "Could not load emergency facilities.", "error");
        }
    }

    if (findFacilitiesBtn) {
        findFacilitiesBtn.addEventListener("click", async function () {
            findFacilitiesBtn.disabled = true;
            try {
                let target = facilitySearchPoint;
                const typed = facilityLocationInput.value.trim();
                if (!target && typed) {
                    target = await resolveTextIfNeeded(null, typed, "facility location");
                    facilitySearchPoint = target;
                    facilityLocationInput.value = target.label;
                }
                if (!target) {
                    if (startPoint) {
                        target = startPoint;
                    } else {
                        const center = map.getCenter();
                        target = { lat: center.lat, lon: center.lng, label: "Current Map Center" };
                    }
                }
                map.setView([target.lat, target.lon], 14);
                await loadFacilities(target.lat, target.lon);
            } catch (err) {
                showStatus(facilityStatus, err.message || "Could not resolve location.", "error");
            } finally {
                findFacilitiesBtn.disabled = false;
            }
        });
    }

    // Layer Visibility Toggles
    if (toggleFacilitiesLayer) {
        toggleFacilitiesLayer.addEventListener("change", function () {
            if (toggleFacilitiesLayer.checked) {
                map.addLayer(facilitiesLayerGroup);
            } else {
                map.removeLayer(facilitiesLayerGroup);
            }
        });
    }

    if (toggleReportsLayer) {
        toggleReportsLayer.addEventListener("change", function () {
            if (toggleReportsLayer.checked) {
                map.addLayer(reportsLayerGroup);
            } else {
                map.removeLayer(reportsLayerGroup);
            }
        });
    }

    // Community Safety Reports Rendering
    function renderReports(reports) {
        reportsLayerGroup.clearLayers();
        reportMarkersById = {};
        if (reportsTotalCount) {
            reportsTotalCount.textContent = String(reports.length);
        }

        if (!communityReportsList) return;
        communityReportsList.innerHTML = "";

        if (!reports.length) {
            communityReportsList.innerHTML = '<p class="muted-text">No community safety reports match the current filter.</p>';
            return;
        }

        reports.forEach(function (report) {
            const symbol = CATEGORY_SYMBOLS[report.category_slug] || "📌";
            const color = report.marker_color || "#475569";

            let marker = null;
            if (report.latitude !== null && report.longitude !== null) {
                marker = L.marker([report.latitude, report.longitude], {
                    icon: createDivIcon(symbol, color)
                });
                marker.bindPopup(
                    "<strong>" + escapeHtml(report.category_label) + "</strong><br>" +
                    "<span><strong>Location:</strong> " + escapeHtml(report.location_name) + "</span><br>" +
                    "<span>" + escapeHtml(report.description) + "</span><br>" +
                    "<small>Reported by @" + escapeHtml(report.author_username) + " on " + escapeHtml(report.created_at) + "</small><br>" +
                    '<small style="color:#b45309;">Community-Reported Concern (Unverified)</small>'
                );
                marker.addTo(reportsLayerGroup);
                reportMarkersById[report.id] = marker;
            }

            const canDelete =
                CURRENT_USER && (CURRENT_USER.role === "admin" || CURRENT_USER.id === report.user_id);

            const item = document.createElement("div");
            item.className = "report-item";
            item.innerHTML =
                '<div class="report-item-top">' +
                '<span class="cat-badge" style="--badge-color:' + escapeHtml(color) + ';">' +
                escapeHtml(report.category_label) +
                "</span>" +
                '<span class="report-unverified-tag">Community-Reported</span>' +
                "</div>" +
                '<div class="report-location">' + escapeHtml(report.location_name) + "</div>" +
                '<p class="report-desc">' + escapeHtml(report.description) + "</p>" +
                '<div class="report-footer">' +
                "<span>By @" + escapeHtml(report.author_username) + " · " + escapeHtml(report.created_at) + " UTC</span>" +
                '<div class="report-actions"></div>' +
                "</div>";

            const actionsEl = item.querySelector(".report-actions");
            if (marker) {
                const focusBtn = document.createElement("button");
                focusBtn.type = "button";
                focusBtn.className = "btn btn-outline btn-xs";
                focusBtn.textContent = "View on Map";
                focusBtn.addEventListener("click", function () {
                    if (toggleReportsLayer && !toggleReportsLayer.checked) {
                        toggleReportsLayer.checked = true;
                        map.addLayer(reportsLayerGroup);
                    }
                    mapContainer.scrollIntoView({ behavior: "smooth", block: "center" });
                    map.setView([report.latitude, report.longitude], 16);
                    marker.openPopup();
                });
                actionsEl.appendChild(focusBtn);
            }

            if (canDelete) {
                const delBtn = document.createElement("button");
                delBtn.type = "button";
                delBtn.className = "btn btn-danger btn-xs";
                delBtn.textContent = "Delete";
                delBtn.addEventListener("click", async function () {
                    if (!confirm("Delete report #" + report.id + "?")) return;
                    try {
                        await fetchJson("/api/reports/" + report.id, {
                            method: "DELETE",
                            headers: { "X-CSRFToken": CSRF_TOKEN }
                        });
                        await refreshReports();
                    } catch (err) {
                        alert(err.message || "Could not delete report.");
                    }
                });
                actionsEl.appendChild(delBtn);
            }

            communityReportsList.appendChild(item);
        });
    }

    async function refreshReports() {
        const category = reportFilterCategory ? reportFilterCategory.value : "all";
        const search = reportSearchInput ? reportSearchInput.value.trim() : "";
        const params = new URLSearchParams({ category: category, search: search });
        try {
            const data = await fetchJson("/api/reports?" + params.toString());
            allReports = data.reports || [];
            renderReports(allReports);
        } catch (err) {
            if (communityReportsList) {
                communityReportsList.innerHTML =
                    '<p class="muted-text">' + escapeHtml(err.message || "Could not load reports.") + "</p>";
            }
        }
    }

    if (reportFilterCategory) {
        reportFilterCategory.addEventListener("change", refreshReports);
    }

    if (reportSearchInput) {
        let searchTimer = null;
        reportSearchInput.addEventListener("input", function () {
            clearTimeout(searchTimer);
            searchTimer = setTimeout(refreshReports, 300);
        });
    }

    if (reportForm) {
        reportForm.addEventListener("submit", async function (event) {
            event.preventDefault();
            showStatus(reportFormStatus, "", "");

            const locationName = reportLocationInput.value.trim();
            const category = reportCategorySelect.value;
            const description = reportDescInput.value.trim();
            const latVal = reportLatInput.value.trim();
            const lonVal = reportLonInput.value.trim();

            if (locationName.length < 3) {
                showStatus(reportFormStatus, "Please enter a valid location name (at least 3 characters).", "error");
                return;
            }
            if (!category) {
                showStatus(reportFormStatus, "Please select a report category.", "error");
                return;
            }
            if (description.length < 10) {
                showStatus(reportFormStatus, "Please provide a description of at least 10 characters.", "error");
                return;
            }

            const submitBtn = document.getElementById("submitReportBtn");
            submitBtn.disabled = true;
            submitBtn.textContent = "Submitting...";

            try {
                const payload = {
                    location_name: locationName,
                    category: category,
                    description: description,
                    latitude: latVal === "" ? null : Number(latVal),
                    longitude: lonVal === "" ? null : Number(lonVal)
                };

                const res = await fetchJson("/api/reports", {
                    method: "POST",
                    headers: {
                        "Content-Type": "application/json",
                        "X-CSRFToken": CSRF_TOKEN
                    },
                    body: JSON.stringify(payload)
                });

                reportForm.reset();
                showStatus(reportFormStatus, "Thank you! Your safety report has been published to the map.", "success");
                await refreshReports();

                if (res.report && res.report.latitude !== null && res.report.longitude !== null) {
                    map.setView([res.report.latitude, res.report.longitude], 15);
                    const createdMarker = reportMarkersById[res.report.id];
                    if (createdMarker) {
                        createdMarker.openPopup();
                    }
                }
            } catch (err) {
                showStatus(reportFormStatus, err.message || "Could not submit report.", "error");
            } finally {
                submitBtn.disabled = false;
                submitBtn.textContent = "Submit Report";
            }
        });
    }

    // Initial render of community reports on page load
    renderReports(allReports);
})();

