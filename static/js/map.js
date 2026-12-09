const CATEGORY_COLORS = {
  food: "#d95d39",
  services: "#2b6cb0",
  retail: "#2f855a",
  entertainment: "#805ad5",
  study: "#b7791f",
};

class InteractiveNeighborhoodMap {
  constructor(options) {
    this.container = document.getElementById("leafletMap");
    this.selectedCard = document.getElementById("mapSelectedCard");
    this.originReadout = document.getElementById("mapOriginReadout");

    this.campus = { name: "PSG Tech (Peelamedu), Coimbatore", lat: 11.0248, lng: 77.0029 };
    this.origin = { ...this.campus, isUser: false };
    this.businesses = [];
    this.selectedId = null;
    this.onSelectBusiness = options.onSelectBusiness || (() => {});
    this.onOpenBusiness = options.onOpenBusiness || (() => {});

    this.map = null;
    this.markersLayer = null;
    this.originLayer = null;
    this.hasFitInitial = false;

    this._initLeaflet();
    this._bindControls();
  }

  _initLeaflet() {
    if (!this.container) return;
    if (typeof window.L === "undefined") {
      this.container.innerHTML = `
        <div style="height:100%;display:grid;place-items:center;padding:24px;text-align:center;color:var(--ink-muted)">
          <div>
            <strong>Leaflet Map Unavailable Offline</strong>
            <p style="margin:6px 0 0;font-size:13px">Connect to the internet to load OpenStreetMap tiles via Leaflet, or browse businesses in the list.</p>
          </div>
        </div>
      `;
      return;
    }

    this.map = window.L.map(this.container, {
      center: [11.0168, 76.9720],
      zoom: 13,
      zoomControl: false,
    });

    window.L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19,
      attribution: "&copy; OpenStreetMap contributors",
    }).addTo(this.map);

    this.originLayer = window.L.layerGroup().addTo(this.map);
    this.markersLayer = window.L.layerGroup().addTo(this.map);
  }

  _bindControls() {
    document.getElementById("mapZoomInBtn")?.addEventListener("click", () => {
      this.map?.zoomIn();
    });
    document.getElementById("mapZoomOutBtn")?.addEventListener("click", () => {
      this.map?.zoomOut();
    });
    document.getElementById("mapResetBtn")?.addEventListener("click", () => {
      this.map?.setView([this.origin.lat, this.origin.lng], 13, { animate: true });
    });
    document.getElementById("mapFitBtn")?.addEventListener("click", () => {
      this.fitToBusinesses();
    });
  }

  configure(campus) {
    if (campus) this.campus = campus;
  }

  invalidateSize() {
    if (this.map) {
      setTimeout(() => this.map.invalidateSize(), 60);
    }
  }

  setOrigin(lat, lng, label, isUser = false) {
    this.origin = { lat, lng, name: label, isUser };
    if (this.originReadout) {
      this.originReadout.textContent = `Origin: ${label}`;
    }
    this._renderOrigin();
    if (this.map) {
      this.map.setView([lat, lng], 13, { animate: true });
    }
  }

  setBusinesses(businesses) {
    this.businesses = businesses || [];
    if (this.selectedId && !this.businesses.some((b) => b.id === this.selectedId)) {
      this.selectedId = null;
      this._renderSelectedCard(null);
    }
    this.render();
    if (!this.hasFitInitial && this.businesses.length > 0) {
      this.hasFitInitial = true;
      this.fitToBusinesses();
    }
  }

  fitToBusinesses() {
    if (!this.map || typeof window.L === "undefined") return;
    const pts = this.businesses.map((b) => [b.lat, b.lng]);
    pts.push([this.origin.lat, this.origin.lng]);
    if (pts.length > 1) {
      const bounds = window.L.latLngBounds(pts);
      this.map.fitBounds(bounds, { padding: [36, 36], maxZoom: 14 });
    } else {
      this.map.setView([this.origin.lat, this.origin.lng], 13);
    }
  }

  selectBusiness(id, centerOnPin = false) {
    this.selectedId = id;
    const biz = this.businesses.find((b) => b.id === id) || null;
    if (biz && centerOnPin && this.map) {
      this.map.flyTo([biz.lat, biz.lng], Math.max(this.map.getZoom(), 14), { duration: 0.55 });
    }
    this._renderSelectedCard(biz);
    this.render();
  }

  _renderOrigin() {
    if (!this.map || !this.originLayer || typeof window.L === "undefined") return;
    this.originLayer.clearLayers();

    // 1 km and 3 km distance rings around selected Coimbatore origin
    window.L.circle([this.origin.lat, this.origin.lng], {
      radius: 1000,
      color: "#2d6a4f",
      weight: 1.5,
      dashArray: "5 5",
      fillColor: "#2d6a4f",
      fillOpacity: 0.04,
      interactive: false,
    }).addTo(this.originLayer);

    window.L.circle([this.origin.lat, this.origin.lng], {
      radius: 3000,
      color: "#2d6a4f",
      weight: 1.2,
      dashArray: "5 5",
      fillOpacity: 0,
      interactive: false,
    }).addTo(this.originLayer);

    const originIcon = window.L.divIcon({
      className: "lbd-pin-wrap",
      html: `<div class="lbd-origin-pin ${this.origin.isUser ? "gps" : ""}"></div>`,
      iconSize: [18, 18],
      iconAnchor: [9, 9],
    });

    window.L.marker([this.origin.lat, this.origin.lng], { icon: originIcon, zIndexOffset: 500 })
      .bindTooltip(`<b>Origin:</b> ${escHtml(this.origin.name)}`, { direction: "top" })
      .addTo(this.originLayer);
  }

  render() {
    if (!this.map || !this.markersLayer || typeof window.L === "undefined") return;
    this._renderOrigin();
    this.markersLayer.clearLayers();

    this.businesses.forEach((biz) => {
      const isSelected = biz.id === this.selectedId;
      const color = CATEGORY_COLORS[biz.category] || "#c84b31";
      const ratingLabel = biz.avg_rating ? biz.avg_rating.toFixed(1) : "•";

      const icon = window.L.divIcon({
        className: "lbd-pin-wrap",
        html: `<div class="lbd-leaflet-pin ${isSelected ? "selected" : ""}" style="background:${color}"><span>${ratingLabel}</span></div>`,
        iconSize: [30, 30],
        iconAnchor: [15, 30],
      });

      const marker = window.L.marker([biz.lat, biz.lng], {
        icon,
        zIndexOffset: isSelected ? 900 : biz.is_featured ? 300 : 100,
      });

      marker.bindTooltip(
        `<strong>${escHtml(biz.name)}</strong><br/>` +
        `${biz.avg_rating ? `★ ${biz.avg_rating}` : "New"} · ${biz.distance_km} km (${biz.walk_minutes}m walk)<br/>` +
        `<span style="color:${biz.is_open_now ? "#15803d" : "#b91c1c"}">${biz.is_open_now ? "Open Now" : "Closed"}</span>` +
        `${biz.student_discount ? " · 🎓 Student Perk" : ""}`,
        { direction: "top", offset: [0, -24] }
      );

      marker.on("click", () => {
        this.selectBusiness(biz.id, false);
        this.onSelectBusiness(biz.id);
      });

      marker.addTo(this.markersLayer);
    });
  }

  _renderSelectedCard(biz) {
    if (!this.selectedCard) return;
    if (!biz) {
      this.selectedCard.classList.add("hidden");
      this.selectedCard.innerHTML = "";
      return;
    }
    this.selectedCard.classList.remove("hidden");
    const mapsUrl = `https://www.google.com/maps/dir/?api=1&destination=${biz.lat},${biz.lng}`;
    this.selectedCard.innerHTML = `
      <div style="min-width:0">
        <strong style="display:block;font-size:14px">${escHtml(biz.name)}</strong>
        <small style="color:var(--ink-muted)">
          ${escHtml(biz.neighborhood)} · ${biz.distance_km} km (${biz.walk_minutes} min walk) ·
          <span class="${biz.is_open_now ? "status-open" : "status-closed"}">${biz.is_open_now ? "Open Now" : "Closed"}</span>
        </small>
      </div>
      <div style="display:flex;gap:6px;flex-shrink:0">
        <a class="btn btn-outline btn-sm" href="${mapsUrl}" target="_blank" rel="noopener">Directions ↗</a>
        <button class="btn btn-primary btn-sm" id="mapPreviewOpenBtn">View Profile</button>
      </div>
    `;
    document.getElementById("mapPreviewOpenBtn")?.addEventListener("click", () => {
      this.onOpenBusiness(biz.id);
    });
  }
}
