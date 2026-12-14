/* Care Atlas — South Hospital Locator */

let allHospitals = [];
let filteredHospitals = [];
let districtGeoJson = null;
const districtBoundsMap = new Map();

let selectedHospitalId = null;
let selectedDistrict = "All";
let selectedSpeciality = "All";
let userLocation = null;
let compareIds = [];

let map;
let markerCluster;
let routeLine = null;
const markerById = new Map();

// DOM
const loadingOverlay = document.getElementById("loadingOverlay");
const searchInput = document.getElementById("searchInput");
const searchSuggestions = document.getElementById("searchSuggestions");
const contactOnlyToggle = document.getElementById("contactOnlyToggle");
const clearFiltersBtn = document.getElementById("clearFiltersBtn");
const toggleListBtn = document.getElementById("toggleListBtn");
const closeListBtn = document.getElementById("closeListBtn");
const listDrawer = document.getElementById("listDrawer");
const listCountBadge = document.getElementById("listCountBadge");
const resultsCount = document.getElementById("resultsCount");
const hospitalListEl = document.getElementById("hospitalList");
const detailsPanel = document.getElementById("detailsPanel");
const detailsContent = document.getElementById("detailsContent");
const closeDetailsBtn = document.getElementById("closeDetailsBtn");
const prevHospitalBtn = document.getElementById("prevHospitalBtn");
const nextHospitalBtn = document.getElementById("nextHospitalBtn");
const compareOpenBtn = document.getElementById("compareOpenBtn");
const compareCountBadge = document.getElementById("compareCountBadge");
const compareModal = document.getElementById("compareModal");
const compareGrid = document.getElementById("compareGrid");
const closeCompareBtn = document.getElementById("closeCompareBtn");
const legendToggleBtn = document.getElementById("legendToggleBtn");
const legendBody = document.getElementById("legendBody");
const themeToggle = document.getElementById("themeToggle");
const themeIcon = document.getElementById("themeIcon");
const toastEl = document.getElementById("toast");

function showToast(msg) {
  toastEl.textContent = msg;
  toastEl.classList.remove("hidden");
  clearTimeout(showToast._t);
  showToast._t = setTimeout(() => toastEl.classList.add("hidden"), 2600);
}

function escapeHtml(str) {
  if (str === null || str === undefined) return "";
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#039;");
}

function haversineKm(lat1, lon1, lat2, lon2) {
  const R = 6371;
  const toRad = (d) => (d * Math.PI) / 180;
  const dLat = toRad(lat2 - lat1);
  const dLon = toRad(lon2 - lon1);
  const a =
    Math.sin(dLat / 2) ** 2 +
    Math.cos(toRad(lat1)) * Math.cos(toRad(lat2)) * Math.sin(dLon / 2) ** 2;
  return 2 * R * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a));
}

function initTheme() {
  const saved = localStorage.getItem("shl-theme") || "light";
  document.documentElement.setAttribute("data-theme", saved);
  themeIcon.textContent = saved === "dark" ? "☀️" : "🌙";

  themeToggle.addEventListener("click", () => {
    const cur = document.documentElement.getAttribute("data-theme") || "light";
    const next = cur === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    localStorage.setItem("shl-theme", next);
    themeIcon.textContent = next === "dark" ? "☀️" : "🌙";
  });
}

function initMap() {
  map = L.map("map", {
    center: [8.48, 77.35],
    zoom: 9,
    zoomControl: false,
  });

  L.control.zoom({ position: "bottomleft" }).addTo(map);

  const osmLayer = L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    attribution: "&copy; OpenStreetMap contributors",
    maxZoom: 19,
  }).addTo(map);

  let fallbackAdded = false;
  osmLayer.on("tileerror", () => {
    if (!fallbackAdded) {
      fallbackAdded = true;
      L.tileLayer(
        "https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{z}/{y}/{x}",
        { attribution: "Tiles &copy; Esri", maxZoom: 19 }
      ).addTo(map);
    }
  });

  markerCluster = L.markerClusterGroup({
    showCoverageOnHover: false,
    maxClusterRadius: 45,
    iconCreateFunction: (cluster) => {
      const count = cluster.getChildCount();
      const size = count > 50 ? 38 : count > 10 ? 32 : 28;
      return L.divIcon({
        html: `<span>${count}</span>`,
        className: "atlas-cluster",
        iconSize: [size, size],
      });
    },
  });
  map.addLayer(markerCluster);
}

async function loadDistrictBoundaries() {
  try {
    const resp = await fetch("data/districts.geojson");
    if (!resp.ok) return;
    districtGeoJson = await resp.json();

    const tints = {
      Tirunelveli: "#1F7A8C",
      Kanyakumari: "#E4572E",
      Thiruvananthapuram: "#1B2A33",
    };

    const layer = L.geoJSON(districtGeoJson, {
      style: (feat) => ({
        color: "#1B2A33",
        weight: 1.3,
        opacity: 0.65,
        fillColor: tints[feat.properties.name] || "#1F7A8C",
        fillOpacity: 0.06,
      }),
      interactive: false,
      onEachFeature: (feat, lyr) => {
        districtBoundsMap.set(feat.properties.name, lyr.getBounds());
        const c = feat.properties.centroid;
        if (c) {
          L.marker(c, {
            interactive: false,
            icon: L.divIcon({
              className: "district-atlas-label",
              html: `<span>${escapeHtml(feat.properties.name.toUpperCase())}</span>`,
              iconSize: [160, 20],
              iconAnchor: [80, 10],
            }),
          }).addTo(map);
        }
      },
    }).addTo(map);

    layer.bringToBack();
  } catch {
    // Non-fatal if districts.geojson is missing
  }
}

function createMarkerIcon(h, isSelected) {
  const isClinic = h.type === "Clinic";
  const color = h.emergency ? "#E4572E" : h.type === "Government" ? "#1B2A33" : "#1F7A8C";
  const size = isSelected ? 34 : 24;
  const ring = h.emergency
    ? `<circle cx="16" cy="16" r="14" fill="none" stroke="#E4572E" stroke-width="1.5"/>`
    : "";

  const shape = isClinic
    ? `<polygon points="16,4 28,16 16,28 4,16" fill="${color}" stroke="#F6F1E7" stroke-width="2"/>`
    : `<path d="M16 3 L27 7 V15 C27 22 22 27 16 29 C10 27 5 22 5 15 V7 Z" fill="${color}" stroke="#F6F1E7" stroke-width="2"/>
       <path d="M16 11 V21 M11 16 H21" stroke="#F6F1E7" stroke-width="2.2" stroke-linecap="round"/>`;

  return L.divIcon({
    className: "custom-svg-marker",
    html: `<svg viewBox="0 0 32 32" width="${size}" height="${size}">${ring}${shape}</svg>`,
    iconSize: [size, size],
    iconAnchor: [size / 2, size / 2],
  });
}

function completenessScore(h) {
  let score = 0;
  const dq = h.data_quality || {};
  if (dq.phone === "verified" || dq.phone === "scraped") score += 3;
  if (dq.website === "verified" || dq.website === "scraped") score += 2;
  if (dq.specialities === "verified" || dq.specialities === "scraped") score += 2;
  if (dq.doctors === "verified" || dq.doctors === "scraped") score += 2;
  if (dq.opening_hours === "verified" || dq.opening_hours === "scraped") score += 1;
  return score;
}

function verifiedCount(h) {
  const dq = h.data_quality || {};
  const keys = ["phone", "website", "specialities", "doctors", "opening_hours"];
  let count = 0;
  keys.forEach((k) => {
    if (dq[k] === "verified" || dq[k] === "scraped") count += 1;
  });
  return count;
}

function updateDistrictCounts() {
  const counts = { All: allHospitals.length, Tirunelveli: 0, Kanyakumari: 0, Thiruvananthapuram: 0 };
  allHospitals.forEach((h) => {
    if (counts[h.district] !== undefined) counts[h.district] += 1;
  });
  document.getElementById("countAll").textContent = counts.All;
  document.getElementById("countTirunelveli").textContent = counts.Tirunelveli;
  document.getElementById("countKanyakumari").textContent = counts.Kanyakumari;
  document.getElementById("countThiruvananthapuram").textContent = counts.Thiruvananthapuram;
}

function updateEmergencyDockPosition() {}

function applyFilters(fitMap = false) {
  const q = searchInput.value.trim().toLowerCase();
  const contactOnly = contactOnlyToggle.checked;

  const hasActiveFilter =
    q.length > 0 || selectedDistrict !== "All" || selectedSpeciality !== "All" || contactOnly;
  clearFiltersBtn.classList.toggle("hidden", !hasActiveFilter);

  filteredHospitals = allHospitals
    .filter((h) => {
      if (selectedDistrict !== "All" && h.district !== selectedDistrict) return false;
      if (selectedSpeciality !== "All" && !(h.specialities || []).includes(selectedSpeciality)) return false;
      if (contactOnly && !(h.phone && h.phone.length > 0) && !h.email && !h.website) return false;
      if (q) {
        const inName = h.name.toLowerCase().includes(q);
        const inSpec = (h.specialities || []).some((s) => s.toLowerCase().includes(q));
        const inAddr = (h.address || "").toLowerCase().includes(q) || h.district.toLowerCase().includes(q);
        if (!inName && !inSpec && !inAddr) return false;
      }
      return true;
    })
    .sort((a, b) => completenessScore(b) - completenessScore(a));

  listCountBadge.textContent = filteredHospitals.length;
  resultsCount.textContent = `Showing ${filteredHospitals.length} of ${allHospitals.length}`;
  renderList();
  renderMarkers();

  if (fitMap && filteredHospitals.length > 0 && map) {
    const bounds = L.latLngBounds(filteredHospitals.map((h) => [h.latitude, h.longitude]));
    const padLeft = listDrawer.classList.contains("open") && window.innerWidth > 768 ? 370 : 30;
    const padRight = !detailsPanel.classList.contains("hidden") && window.innerWidth > 768 ? 410 : 30;
    map.fitBounds(bounds, {
      paddingTopLeft: [padLeft, 130],
      paddingBottomRight: [padRight, 70],
      maxZoom: 13,
    });
  }
}

function renderList() {
  if (filteredHospitals.length === 0) {
    hospitalListEl.innerHTML = `<p class="card-meta" style="padding:1rem;text-align:center;">No hospitals match your filters.</p>`;
    return;
  }

  hospitalListEl.innerHTML = filteredHospitals
    .slice(0, 150)
    .map((h) => {
      const active = h.id === selectedHospitalId ? "active" : "";
      const checked = compareIds.includes(h.id) ? "checked" : "";
      return `
        <div class="hospital-card ${active}" data-id="${escapeHtml(h.id)}" role="listitem" tabindex="0">
          <div class="card-row-top">
            <h3 class="card-title" title="${escapeHtml(h.name)}">${escapeHtml(h.name)}</h3>
            ${h.emergency ? '<span class="stamp-badge stamp-emergency">24/7</span>' : ""}
          </div>
          <p class="card-meta">${escapeHtml(h.district)} · ${escapeHtml(h.type)}</p>
          <div class="card-footer-row">
            <label class="compare-check" onclick="event.stopPropagation()">
              <input type="checkbox" class="compare-cb" data-id="${escapeHtml(h.id)}" ${checked} />
              Compare
            </label>
          </div>
        </div>
      `;
    })
    .join("");

  hospitalListEl.querySelectorAll(".hospital-card").forEach((card) => {
    const id = card.getAttribute("data-id");
    card.addEventListener("click", () => selectHospital(id, true));
    card.addEventListener("mouseenter", () => {
      const m = markerById.get(id);
      if (m) m.bindTooltip(card.querySelector(".card-title").textContent).openTooltip();
    });
    card.addEventListener("mouseleave", () => {
      const m = markerById.get(id);
      if (m) m.closeTooltip();
    });
  });

  hospitalListEl.querySelectorAll(".compare-cb").forEach((cb) => {
    cb.addEventListener("change", (e) => toggleCompare(e.target.getAttribute("data-id"), e.target.checked));
  });
}

function renderMarkers() {
  markerCluster.clearLayers();
  markerById.clear();

  filteredHospitals.forEach((h) => {
    const marker = L.marker([h.latitude, h.longitude], {
      icon: createMarkerIcon(h, h.id === selectedHospitalId),
      title: h.name,
    });
    marker.on("click", () => selectHospital(h.id, true));
    markerCluster.addLayer(marker);
    markerById.set(h.id, marker);
  });
}

function selectHospital(id, fly = true) {
  const h = allHospitals.find((x) => x.id === id);
  if (!h) return;

  // Enforce single overlay panel on screens < 1400px
  if (window.innerWidth < 1400 && listDrawer.classList.contains("open")) {
    listDrawer.classList.remove("open");
    toggleListBtn.setAttribute("aria-expanded", "false");
  }

  selectedHospitalId = id;
  window.location.hash = `hospital=${encodeURIComponent(id)}`;
  renderList();
  renderMarkers();

  if (fly && map) {
    map.flyTo([h.latitude, h.longitude], Math.max(map.getZoom(), 15), { duration: 0.65 });
  }

  if (routeLine) {
    map.removeLayer(routeLine);
    routeLine = null;
  }
  if (userLocation) {
    routeLine = L.polyline(
      [[userLocation.lat, userLocation.lon], [h.latitude, h.longitude]],
      { color: "#E4572E", weight: 2.5, dashArray: "6 6" }
    ).addTo(map);
  }

  renderCaseFile(h);
  detailsPanel.classList.remove("hidden");
  updateEmergencyDockPosition();
  updatePrevNextButtons();
}

function renderCaseFile(h) {
  const hasPhone = h.phone && h.phone.length > 0;
  const hasEmail = Boolean(h.email);
  const hasWebsite = Boolean(h.website);
  const hasSpecs = h.specialities && h.specialities.length > 0;
  const hasDoctors = h.doctors && h.doctors.length > 0;
  const hasHours = Boolean(h.opening_hours);
  const hasFacilities = h.facilities && h.facilities.length > 0;
  const anyMissing = !hasPhone || !hasEmail || !hasWebsite || !hasDoctors || !hasHours || !hasFacilities;

  const firstPhone = hasPhone ? h.phone[0].replace(/\s+/g, "") : null;
  const directionsUrl = `https://www.openstreetmap.org/directions?to=${h.latitude},${h.longitude}`;
  const suggestSubject = encodeURIComponent(`Correction for ${h.name} (${h.id})`);
  const suggestBody = encodeURIComponent(`Hospital: ${h.name}\nID: ${h.id}\nDistrict: ${h.district}\n\nSuggested correction:\n`);
  const suggestUrl = `mailto:?subject=${suggestSubject}&body=${suggestBody}`;
  const inferredBadge =
    h.data_quality && h.data_quality.specialities === "inferred"
      ? `<span class="badge-inferred">Inferred</span>`
      : "";

  detailsContent.innerHTML = `
    <h2 id="detailName" class="case-heading">${escapeHtml(h.name)}</h2>
    <div class="stamp-row">
      <span class="stamp-badge">${escapeHtml(h.type)}</span>
      ${h.emergency ? '<span class="stamp-badge stamp-emergency">OPEN 24/7</span>' : ""}
      <span class="stamp-badge stamp-meter">Details: ${verifiedCount(h)} of 5 verified</span>
    </div>

    <div class="case-section">
      <h3>Where</h3>
      ${h.address ? `<p style="margin:0 0 0.25rem;font-size:0.86rem;">${escapeHtml(h.address)}</p>` : ""}
      <p style="margin:0;font-size:0.8rem;color:var(--ink-muted);">${escapeHtml(h.district)}, ${escapeHtml(h.state)}</p>
    </div>

    ${
      hasPhone || hasEmail || hasWebsite
        ? `<div class="case-section">
            <h3>Reach</h3>
            ${firstPhone ? `<a class="big-call-btn" href="tel:${escapeHtml(firstPhone)}">📞 ${escapeHtml(h.phone[0])}</a>` : ""}
            ${hasEmail ? `<p style="margin:0.25rem 0;font-size:0.82rem;"><strong>Email:</strong> <a href="mailto:${escapeHtml(h.email)}">${escapeHtml(h.email)}</a></p>` : ""}
            ${hasWebsite ? `<p style="margin:0.25rem 0;font-size:0.82rem;"><strong>Web:</strong> <a href="${escapeHtml(h.website)}" target="_blank" rel="noopener noreferrer">${escapeHtml(h.website)}</a></p>` : ""}
          </div>`
        : ""
    }

    ${
      hasSpecs
        ? `<div class="case-section">
            <h3>Treats ${inferredBadge}</h3>
            <div class="chips">${h.specialities.map((s) => `<span class="chip">${escapeHtml(s)}</span>`).join("")}</div>
          </div>`
        : ""
    }

    ${
      hasDoctors
        ? `<div class="case-section">
            <h3>Doctors</h3>
            <ul style="margin:0;padding-left:1.1rem;font-size:0.82rem;">${h.doctors.map((d) => `<li><strong>${escapeHtml(d.name)}</strong> — ${escapeHtml(d.speciality)}</li>`).join("")}</ul>
          </div>`
        : ""
    }

    ${
      hasHours
        ? `<div class="case-section"><h3>Hours</h3><p style="margin:0;font-size:0.84rem;font-family:var(--font-mono);">${escapeHtml(h.opening_hours)}</p></div>`
        : ""
    }

    ${
      hasFacilities
        ? `<div class="case-section"><h3>Facilities</h3><div class="chips">${h.facilities.map((f) => `<span class="chip">${escapeHtml(f)}</span>`).join("")}</div></div>`
        : ""
    }

    ${
      anyMissing
        ? `<p class="missing-note">Some details are not available for this hospital. Please call or visit the hospital to confirm.</p>`
        : ""
    }

    <div class="case-actions">
      <a class="atlas-btn" href="${directionsUrl}" target="_blank" rel="noopener noreferrer">🧭 Directions</a>
      <button id="shareHospitalBtn" class="atlas-btn" type="button">🔗 Share</button>
      <a class="atlas-btn" href="${suggestUrl}" style="grid-column:1 / -1;justify-content:center;">✏️ Suggest a correction</a>
    </div>
  `;

  document.getElementById("shareHospitalBtn").addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(window.location.href);
      showToast("Case file link copied!");
    } catch {
      showToast("Copy the URL from your address bar.");
    }
  });
}

function closeDetails() {
  detailsPanel.classList.add("hidden");
  selectedHospitalId = null;
  if (routeLine) {
    map.removeLayer(routeLine);
    routeLine = null;
  }
  history.replaceState(null, "", window.location.pathname + window.location.search);
  updateEmergencyDockPosition();
  renderList();
  renderMarkers();
}

function updatePrevNextButtons() {
  const idx = filteredHospitals.findIndex((h) => h.id === selectedHospitalId);
  prevHospitalBtn.disabled = idx <= 0;
  nextHospitalBtn.disabled = idx === -1 || idx >= filteredHospitals.length - 1;
}

function navigateHospital(delta) {
  const idx = filteredHospitals.findIndex((h) => h.id === selectedHospitalId);
  if (idx === -1) return;
  const next = idx + delta;
  if (next >= 0 && next < filteredHospitals.length) {
    selectHospital(filteredHospitals[next].id, true);
  }
}

function toggleCompare(id, add) {
  if (add) {
    if (compareIds.length >= 3) {
      showToast("You can compare up to 3 hospitals.");
      renderList();
      return;
    }
    if (!compareIds.includes(id)) compareIds.push(id);
  } else {
    compareIds = compareIds.filter((x) => x !== id);
  }
  compareCountBadge.textContent = compareIds.length;
  compareOpenBtn.classList.toggle("hidden", compareIds.length === 0);
}

function openCompareModal() {
  const items = compareIds.map((id) => allHospitals.find((h) => h.id === id)).filter(Boolean);
  compareGrid.innerHTML = items
    .map(
      (h) => `
      <div class="compare-col">
        <h3 style="margin:0 0 0.3rem;font-family:var(--font-serif);font-size:1rem;">${escapeHtml(h.name)}</h3>
        <p class="card-meta">${escapeHtml(h.district)} · ${escapeHtml(h.type)}</p>
        <p style="font-size:0.8rem;"><strong>24/7 Emergency:</strong> ${h.emergency ? "Yes" : "No"}</p>
        <p style="font-size:0.8rem;"><strong>Phone:</strong> ${h.phone && h.phone[0] ? escapeHtml(h.phone[0]) : "—"}</p>
        <p style="font-size:0.8rem;"><strong>Specialities:</strong> ${escapeHtml((h.specialities || []).slice(0, 4).join(", "))}</p>
      </div>
    `
    )
    .join("");
  compareModal.classList.remove("hidden");
}

function handleEmergencyNow() {
  if (!navigator.geolocation) {
    showToast("Geolocation is not supported.");
    return;
  }
  emergencyNowBtn.textContent = "LOCATING...";
  navigator.geolocation.getCurrentPosition(
    (pos) => {
      userLocation = { lat: pos.coords.latitude, lon: pos.coords.longitude };
      emergencyNowBtn.innerHTML = '<span class="pulse-dot" aria-hidden="true"></span> EMERGENCY NOW';

      const nearest = allHospitals
        .filter((h) => h.emergency)
        .map((h) => ({ ...h, _km: haversineKm(userLocation.lat, userLocation.lon, h.latitude, h.longitude) }))
        .sort((a, b) => a._km - b._km)
        .slice(0, 3);

      if (nearest.length === 0) {
        showToast("No 24/7 emergency hospitals found.");
        return;
      }

      emergencyList.innerHTML = nearest
        .map((h) => {
          const phone = h.phone && h.phone[0] ? h.phone[0].replace(/\s+/g, "") : null;
          const dir = `https://www.openstreetmap.org/directions?to=${h.latitude},${h.longitude}`;
          return `
            <div class="emergency-item">
              <div>
                <strong>${escapeHtml(h.name)}</strong>
                <div class="mono-sub">${h._km.toFixed(1)} km · ${escapeHtml(h.district)}</div>
              </div>
              <div class="emergency-item-actions">
                ${phone ? `<a class="atlas-btn btn-xs" href="tel:${escapeHtml(phone)}">Call</a>` : ""}
                <a class="atlas-btn btn-xs" href="${dir}" target="_blank" rel="noopener noreferrer">Go</a>
              </div>
            </div>
          `;
        })
        .join("");

      emergencyPanel.classList.remove("hidden");
      selectHospital(nearest[0].id, true);
    },
    () => {
      emergencyNowBtn.innerHTML = '<span class="pulse-dot" aria-hidden="true"></span> EMERGENCY NOW';
      showToast("Unable to access your location.");
    },
    { timeout: 10000 }
  );
}

function updateSuggestions() {
  const q = searchInput.value.trim().toLowerCase();
  if (q.length < 2) {
    searchSuggestions.classList.add("hidden");
    return;
  }

  const hospMatches = allHospitals.filter((h) => h.name.toLowerCase().includes(q)).slice(0, 4);
  const specSet = new Set();
  allHospitals.forEach((h) => (h.specialities || []).forEach((s) => { if (s.toLowerCase().includes(q)) specSet.add(s); }));
  const specMatches = Array.from(specSet).slice(0, 3);
  const areaMatches = ["Tirunelveli", "Kanyakumari", "Thiruvananthapuram"].filter((d) => d.toLowerCase().includes(q));

  if (!hospMatches.length && !specMatches.length && !areaMatches.length) {
    searchSuggestions.classList.add("hidden");
    return;
  }

  let html = "";
  if (hospMatches.length) {
    html += `<div class="suggestion-group-title">Hospitals</div>`;
    html += hospMatches.map((h) => `<button class="suggestion-item" data-type="hospital" data-val="${escapeHtml(h.id)}"><span>${escapeHtml(h.name)}</span><span class="mono-sub">${escapeHtml(h.district)}</span></button>`).join("");
  }
  if (specMatches.length) {
    html += `<div class="suggestion-group-title">Specialities</div>`;
    html += specMatches.map((s) => `<button class="suggestion-item" data-type="spec" data-val="${escapeHtml(s)}"><span>${escapeHtml(s)}</span></button>`).join("");
  }
  if (areaMatches.length) {
    html += `<div class="suggestion-group-title">Areas</div>`;
    html += areaMatches.map((a) => `<button class="suggestion-item" data-type="area" data-val="${escapeHtml(a)}"><span>${escapeHtml(a)}</span></button>`).join("");
  }

  searchSuggestions.innerHTML = html;
  searchSuggestions.classList.remove("hidden");

  searchSuggestions.querySelectorAll(".suggestion-item").forEach((btn) => {
    btn.addEventListener("click", () => {
      const type = btn.getAttribute("data-type");
      const val = btn.getAttribute("data-val");
      searchSuggestions.classList.add("hidden");
      if (type === "hospital") selectHospital(val, true);
      else if (type === "spec") {
        searchInput.value = val;
        applyFilters(true);
      } else if (type === "area") {
        document.querySelector(`.district-pill[data-district="${val}"]`)?.click();
      }
    });
  });
}

async function loadHospitals() {
  try {
    const resp = await fetch("data/hospitals.json");
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    allHospitals = await resp.json();
    updateDistrictCounts();
    applyFilters(false);

    const hash = window.location.hash;
    if (hash.startsWith("#hospital=")) {
      selectHospital(decodeURIComponent(hash.slice("#hospital=".length)), true);
    }
  } catch {
    resultsCount.textContent = "Failed to load data";
    showToast("Could not load data/hospitals.json.");
  } finally {
    setTimeout(() => loadingOverlay.classList.add("fade-out"), 550);
  }
}

// Event Listeners
searchInput.addEventListener("input", () => {
  applyFilters(false);
  updateSuggestions();
});
document.addEventListener("click", (e) => {
  if (!e.target.closest(".command-bar-wrap")) searchSuggestions.classList.add("hidden");
});
contactOnlyToggle.addEventListener("change", () => applyFilters(true));

clearFiltersBtn.addEventListener("click", () => {
  searchInput.value = "";
  contactOnlyToggle.checked = false;
  selectedDistrict = "All";
  selectedSpeciality = "All";
  document.querySelectorAll(".district-pill").forEach((b) => b.classList.toggle("active", b.getAttribute("data-district") === "All"));
  document.querySelectorAll(".spec-chip").forEach((b) => b.classList.toggle("active", b.getAttribute("data-spec") === "All"));
  applyFilters(true);
});

document.querySelectorAll(".district-pill").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".district-pill").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    selectedDistrict = btn.getAttribute("data-district");
    applyFilters(false);
    if (selectedDistrict === "All") map.flyTo([8.48, 77.35], 9, { duration: 0.6 });
    else if (districtBoundsMap.has(selectedDistrict)) map.flyToBounds(districtBoundsMap.get(selectedDistrict), { duration: 0.6 });
  });
});

document.querySelectorAll(".spec-chip").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".spec-chip").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    selectedSpeciality = btn.getAttribute("data-spec");
    applyFilters(true);
  });
});

toggleListBtn.addEventListener("click", () => {
  const open = listDrawer.classList.toggle("open");
  toggleListBtn.setAttribute("aria-expanded", String(open));
  if (open && window.innerWidth < 1400 && !detailsPanel.classList.contains("hidden")) {
    closeDetails();
  }
  updateEmergencyDockPosition();
});
closeListBtn.addEventListener("click", () => {
  listDrawer.classList.remove("open");
  toggleListBtn.setAttribute("aria-expanded", "false");
  updateEmergencyDockPosition();
});

legendToggleBtn.addEventListener("click", () => {
  const hidden = legendBody.classList.toggle("hidden");
  legendToggleBtn.setAttribute("aria-expanded", String(!hidden));
  legendToggleBtn.textContent = hidden ? "Legend ▸" : "Legend ▾";
});

closeDetailsBtn.addEventListener("click", closeDetails);
prevHospitalBtn.addEventListener("click", () => navigateHospital(-1));
nextHospitalBtn.addEventListener("click", () => navigateHospital(1));
compareOpenBtn.addEventListener("click", openCompareModal);
closeCompareBtn.addEventListener("click", () => compareModal.classList.add("hidden"));

document.addEventListener("keydown", (e) => {
  if (e.key === "/" && document.activeElement !== searchInput) {
    e.preventDefault();
    searchInput.focus();
  } else if (e.key === "Escape") {
    searchSuggestions.classList.add("hidden");
    compareModal.classList.add("hidden");
    if (!detailsPanel.classList.contains("hidden")) closeDetails();
  } else if (e.key === "ArrowLeft" && !detailsPanel.classList.contains("hidden")) {
    navigateHospital(-1);
  } else if (e.key === "ArrowRight" && !detailsPanel.classList.contains("hidden")) {
    navigateHospital(1);
  }
});

initTheme();
initMap();
loadDistrictBoundaries();
loadHospitals();
