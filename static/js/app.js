const state = {
  user: null,
  config: null,
  view: "discover",
  businesses: [],
  allBusinesses: [],
  events: [],
  bookmarks: [],
  origin: { lat: 11.0248, lng: 77.0029, label: "PSG Tech (Peelamedu), Coimbatore", isUser: false },
  filters: {
    q: "",
    category: "all",
    prices: new Set(),
    min_rating: "",
    radius_km: "",
    open_now: false,
    late_night: false,
    student_discount: false,
    verified: false,
    sort: "featured",
  },
  authMode: "login",
  suggestIndex: -1,
  suggestItems: [],
  activeBusinessId: null,
};

let mapWidget = null;
let searchDebounce = null;

document.addEventListener("DOMContentLoaded", async () => {
  mapWidget = new InteractiveNeighborhoodMap({
    onSelectBusiness: (id) => highlightBusinessCard(id),
    onOpenBusiness: (id) => openBusinessModal(id),
  });

  bindNavigation();
  bindFilters();
  bindSearchAutocomplete();
  bindAuthModal();
  bindBusinessFormModal();
  bindEventFormModal();
  bindLocationToggle();

  await loadInitialData();
});

async function loadInitialData() {
  try {
    const [cfg, me, evRes] = await Promise.all([
      API.get("/api/config"),
      API.get("/api/auth/me"),
      API.get("/api/events"),
    ]);
    state.config = cfg;
    state.user = me.user;
    state.events = evRes.events || [];

    if (cfg.campus) {
      state.origin = { ...cfg.campus, label: cfg.campus.name, isUser: false };
      mapWidget.configure(cfg.campus);
      mapWidget.setOrigin(cfg.campus.lat, cfg.campus.lng, cfg.campus.name, false);
    }

    renderCategoryChips();
    renderDemoAccounts();
    updateAuthUI();
    updateEventBadge();
    await fetchBusinesses(true);
    await refreshBookmarks();
    renderEvents();
  } catch (err) {
    showToast(err.message || "Failed to load directory data.", true);
  }
}

/* ==================== NAVIGATION ==================== */
function bindNavigation() {
  document.querySelectorAll(".nav-tab").forEach((btn) => {
    btn.addEventListener("click", () => switchView(btn.dataset.view));
  });
  document.getElementById("brandHomeLink")?.addEventListener("click", (e) => {
    e.preventDefault();
    switchView("discover");
  });

  // Mobile List / Map toggle
  const split = document.getElementById("discoverSplit");
  const listBtn = document.getElementById("mobileListBtn");
  const mapBtn = document.getElementById("mobileMapBtn");
  listBtn?.addEventListener("click", () => {
    split?.classList.remove("show-map");
    listBtn.classList.add("active");
    mapBtn?.classList.remove("active");
  });
  mapBtn?.addEventListener("click", () => {
    split?.classList.add("show-map");
    mapBtn.classList.add("active");
    listBtn?.classList.remove("active");
    mapWidget?.invalidateSize();
    mapWidget?.render();
  });

  // Close modals on backdrop click or close buttons
  const closePairs = [
    ["businessModalBackdrop", "closeBusinessModal"],
    ["authModalBackdrop", "closeAuthModal"],
    ["bizFormModalBackdrop", "closeBizFormModal"],
    ["bizFormModalBackdrop", "cancelBizFormBtn"],
    ["eventFormModalBackdrop", "closeEventFormModal"],
  ];
  closePairs.forEach(([bdId, btnId]) => {
    const bd = document.getElementById(bdId);
    document.getElementById(btnId)?.addEventListener("click", () => bd?.classList.add("hidden"));
    bd?.addEventListener("click", (e) => {
      if (e.target === bd) bd.classList.add("hidden");
    });
  });
}

function switchView(viewName) {
  state.view = viewName;
  document.querySelectorAll(".nav-tab").forEach((t) => {
    t.classList.toggle("active", t.dataset.view === viewName);
  });
  document.querySelectorAll(".view-section").forEach((sec) => {
    sec.classList.toggle("active", sec.id === `view-${viewName}`);
  });
  if (viewName === "discover") mapWidget?.invalidateSize();
  if (viewName === "events") renderEvents();
  if (viewName === "saved") renderSaved();
  if (viewName === "dashboard") loadOwnerDashboard();
}

/* ==================== LOCATION ORIGIN ==================== */
function bindLocationToggle() {
  const hubSelect = document.getElementById("originHubSelect");
  const btn = document.getElementById("locationToggleBtn");
  const lbl = document.getElementById("locationLabel");

  const applyHub = (hubId) => {
    const hubs = state.config?.hubs || [
      { id: "psg", name: "PSG Tech (Peelamedu)", lat: 11.0248, lng: 77.0029 },
      { id: "gandhipuram", name: "Gandhipuram Central", lat: 11.0168, lng: 76.9558 },
      { id: "rspuram", name: "R.S. Puram", lat: 11.0080, lng: 76.9502 },
      { id: "racecourse", name: "Race Course Road", lat: 11.0011, lng: 76.9776 },
    ];
    const hub = hubs.find((h) => h.id === hubId) || hubs[0];
    state.origin = { lat: hub.lat, lng: hub.lng, label: hub.name, isUser: false };
    btn?.classList.remove("gps-active");
    if (lbl) lbl.textContent = "My GPS";
    mapWidget.setOrigin(hub.lat, hub.lng, hub.name, false);
    fetchBusinesses();
  };

  hubSelect?.addEventListener("change", () => applyHub(hubSelect.value));

  btn?.addEventListener("click", () => {
    if (state.origin.isUser) {
      applyHub(hubSelect?.value || "psg");
      return;
    }
    if (!navigator.geolocation) {
      showToast("Geolocation unavailable in this browser; using selected Coimbatore hub.", true);
      return;
    }
    lbl.textContent = "Locating...";
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        const { latitude, longitude } = pos.coords;
        state.origin = { lat: latitude, lng: longitude, label: "Your GPS Location", isUser: true };
        btn.classList.add("gps-active");
        lbl.textContent = "GPS Active";
        mapWidget.setOrigin(latitude, longitude, "Your GPS Location", true);
        fetchBusinesses();
      },
      () => {
        lbl.textContent = "My GPS";
        showToast("Location permission declined — using selected Coimbatore hub.", true);
      },
      { timeout: 6000 }
    );
  });
}

/* ==================== SEARCH & AUTOCOMPLETE ==================== */
function bindSearchAutocomplete() {
  const input = document.getElementById("searchInput");
  const clearBtn = document.getElementById("searchClearBtn");
  const dropdown = document.getElementById("suggestDropdown");

  const runSearch = () => {
    state.filters.q = input.value.trim();
    clearBtn.classList.toggle("hidden", !state.filters.q);
    fetchBusinesses();
  };

  input?.addEventListener("input", () => {
    clearTimeout(searchDebounce);
    const val = input.value.trim();
    clearBtn.classList.toggle("hidden", !val);
    searchDebounce = setTimeout(async () => {
      state.filters.q = val;
      fetchBusinesses();
      await loadSuggestions(val);
    }, 180);
  });

  input?.addEventListener("focus", async () => {
    await loadSuggestions(input.value.trim());
  });

  input?.addEventListener("keydown", (e) => {
    if (dropdown.classList.contains("hidden")) {
      if (e.key === "Enter") runSearch();
      return;
    }
    if (e.key === "ArrowDown") {
      e.preventDefault();
      state.suggestIndex = Math.min(state.suggestItems.length - 1, state.suggestIndex + 1);
      renderSuggestions();
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      state.suggestIndex = Math.max(-1, state.suggestIndex - 1);
      renderSuggestions();
    } else if (e.key === "Enter") {
      e.preventDefault();
      if (state.suggestIndex >= 0 && state.suggestItems[state.suggestIndex]) {
        pickSuggestion(state.suggestItems[state.suggestIndex]);
      } else {
        dropdown.classList.add("hidden");
        runSearch();
      }
    } else if (e.key === "Escape") {
      dropdown.classList.add("hidden");
    }
  });

  clearBtn?.addEventListener("click", () => {
    input.value = "";
    state.filters.q = "";
    clearBtn.classList.add("hidden");
    dropdown.classList.add("hidden");
    fetchBusinesses();
  });

  document.addEventListener("click", (e) => {
    if (!e.target.closest("#searchWrap")) {
      dropdown?.classList.add("hidden");
    }
  });
}

async function loadSuggestions(q) {
  try {
    const res = await API.get(`/api/search/suggest?q=${encodeURIComponent(q)}`);
    state.suggestItems = res.suggestions || [];
    state.suggestIndex = -1;
    renderSuggestions();
  } catch {
    // Ignore transient errors
  }
}

function renderSuggestions() {
  const dropdown = document.getElementById("suggestDropdown");
  if (!dropdown) return;
  if (!state.suggestItems.length) {
    dropdown.classList.add("hidden");
    return;
  }
  dropdown.innerHTML = state.suggestItems
    .map(
      (item, idx) => `
      <button type="button" class="suggest-item ${idx === state.suggestIndex ? "active" : ""}" data-suggest-idx="${idx}">
        <span class="suggest-main">
          <strong>${escHtml(item.label)}</strong>
          <span>${escHtml(item.sub)}</span>
        </span>
        <span class="suggest-kind">${escHtml(item.type)}</span>
      </button>
    `
    )
    .join("");
  dropdown.classList.remove("hidden");
  dropdown.querySelectorAll("[data-suggest-idx]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const item = state.suggestItems[Number(btn.dataset.suggestIdx)];
      if (item) pickSuggestion(item);
    });
  });
}

function pickSuggestion(item) {
  const dropdown = document.getElementById("suggestDropdown");
  const input = document.getElementById("searchInput");
  dropdown?.classList.add("hidden");
  if (item.type === "business") {
    switchView("discover");
    openBusinessModal(item.id);
  } else if (item.type === "category") {
    switchView("discover");
    state.filters.category = item.id;
    state.filters.q = "";
    if (input) input.value = "";
    renderCategoryChips();
    fetchBusinesses();
  } else if (item.type === "event") {
    switchView("events");
  }
}

/* ==================== FILTERS & DIRECTORY ==================== */
function renderCategoryChips() {
  const wrap = document.getElementById("categoryChips");
  if (!wrap) return;
  const cats = [{ id: "all", label: "All Local Spots" }, ...(state.config?.categories || [])];
  wrap.innerHTML = cats
    .map(
      (c) => `
      <button class="cat-chip ${state.filters.category === c.id ? "active" : ""}" data-cat="${c.id}">
        ${escHtml(c.label)}
      </button>
    `
    )
    .join("");
  wrap.querySelectorAll(".cat-chip").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.filters.category = btn.dataset.cat;
      renderCategoryChips();
      fetchBusinesses();
    });
  });
}

function bindFilters() {
  document.querySelectorAll(".filter-pill[data-filter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const key = btn.dataset.filter;
      state.filters[key] = !state.filters[key];
      btn.classList.toggle("active", state.filters[key]);
      fetchBusinesses();
    });
  });

  document.querySelectorAll(".price-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const p = btn.dataset.price;
      if (state.filters.prices.has(p)) {
        state.filters.prices.delete(p);
        btn.classList.remove("active");
      } else {
        state.filters.prices.add(p);
        btn.classList.add("active");
      }
      fetchBusinesses();
    });
  });

  document.getElementById("ratingFilter")?.addEventListener("change", (e) => {
    state.filters.min_rating = e.target.value;
    fetchBusinesses();
  });
  document.getElementById("radiusFilter")?.addEventListener("change", (e) => {
    state.filters.radius_km = e.target.value;
    fetchBusinesses();
  });
  document.getElementById("sortSelect")?.addEventListener("change", (e) => {
    state.filters.sort = e.target.value;
    fetchBusinesses();
  });

  document.getElementById("resetFiltersBtn")?.addEventListener("click", () => {
    state.filters = {
      q: "",
      category: "all",
      prices: new Set(),
      min_rating: "",
      radius_km: "",
      open_now: false,
      late_night: false,
      student_discount: false,
      verified: false,
      sort: "featured",
    };
    const input = document.getElementById("searchInput");
    if (input) input.value = "";
    document.getElementById("searchClearBtn")?.classList.add("hidden");
    document.querySelectorAll(".filter-pill").forEach((b) => b.classList.remove("active"));
    document.querySelectorAll(".price-btn").forEach((b) => b.classList.remove("active"));
    document.getElementById("ratingFilter").value = "";
    document.getElementById("radiusFilter").value = "";
    document.getElementById("sortSelect").value = "featured";
    renderCategoryChips();
    fetchBusinesses();
  });
}

async function fetchBusinesses(isInitial = false) {
  const params = new URLSearchParams();
  params.set("lat", state.origin.lat);
  params.set("lng", state.origin.lng);
  if (state.filters.q) params.set("q", state.filters.q);
  if (state.filters.category && state.filters.category !== "all") params.set("category", state.filters.category);
  if (state.filters.prices.size) params.set("price", [...state.filters.prices].join(","));
  if (state.filters.min_rating) params.set("min_rating", state.filters.min_rating);
  if (state.filters.radius_km) params.set("radius_km", state.filters.radius_km);
  if (state.filters.open_now) params.set("open_now", "1");
  if (state.filters.late_night) params.set("late_night", "1");
  if (state.filters.student_discount) params.set("student_discount", "1");
  if (state.filters.verified) params.set("verified", "1");
  params.set("sort", state.filters.sort);

  const res = await API.get(`/api/businesses?${params.toString()}`);
  state.businesses = res.businesses || [];
  if (isInitial) {
    state.allBusinesses = state.businesses;
    renderSpotlight();
  }
  renderBusinessGrid();
  mapWidget.setBusinesses(state.businesses);
}

function renderSpotlight() {
  const all = state.allBusinesses;
  const featured = all.filter((b) => b.is_featured);
  const studentCount = all.filter((b) => b.student_discount).length;
  const lateCount = all.filter((b) => b.is_late_night).length;

  const statsEl = document.getElementById("heroStats");
  if (statsEl) {
    statsEl.innerHTML = `
      <span class="stat-pill">✓ ${all.filter((b) => b.is_verified).length} Verified Shops</span>
      <span class="stat-pill">🎓 ${studentCount} Student Deals</span>
      <span class="stat-pill">🌙 ${lateCount} Late-Night Spots</span>
    `;
  }

  const carousel = document.getElementById("spotlightCarousel");
  if (!carousel) return;
  carousel.innerHTML = featured
    .slice(0, 4)
    .map((b) => {
      const promo = b.promotions?.[0];
      return `
        <div class="spotlight-card" data-open-biz="${b.id}">
          <img src="${escHtml(b.cover_image)}" alt="${escHtml(b.name)}" />
          <div class="spotlight-meta">
            <span class="spotlight-tag">${escHtml(promo ? promo.badge_text : "Featured Pick")}</span>
            <strong>${escHtml(b.name)}</strong>
            <small>${escHtml(promo ? promo.title : b.student_discount_text || b.subcategory)}</small>
          </div>
        </div>
      `;
    })
    .join("");
  carousel.querySelectorAll("[data-open-biz]").forEach((el) => {
    el.addEventListener("click", () => openBusinessModal(Number(el.dataset.openBiz)));
  });
}

function buildBusinessCardHtml(b) {
  const promo = b.promotions?.[0];
  return `
    <article class="biz-card" data-card-id="${b.id}">
      <div class="biz-cover-wrap" data-open-biz="${b.id}">
        <img src="${escHtml(b.cover_image)}" alt="${escHtml(b.name)}" loading="lazy" />
        <div class="biz-badges-top">
          <div class="badge-stack">
            ${b.is_featured ? '<span class="badge badge-featured">★ Featured</span>' : ""}
            ${b.is_verified ? '<span class="badge badge-verified">✓ Verified</span>' : ""}
            ${b.is_late_night ? '<span class="badge">🌙 Late-Night</span>' : ""}
          </div>
          <button class="bookmark-btn ${b.is_bookmarked ? "saved" : ""}" data-bookmark-id="${b.id}" title="Save spot" aria-label="Save ${escHtml(b.name)}">
            ${b.is_bookmarked ? "♥" : "♡"}
          </button>
        </div>
      </div>
      <div class="biz-body">
        <div class="biz-title-row">
          <h3 class="biz-title" data-open-biz="${b.id}">${escHtml(b.name)}</h3>
          <span class="rating-pill">
            <span class="star">★</span> ${b.review_count ? b.avg_rating.toFixed(1) : "New"}
            <small style="color:var(--ink-muted)">(${b.review_count})</small>
          </span>
        </div>
        <div class="biz-sub">
          <span>${escHtml(b.subcategory)}</span> ·
          <span>${escHtml(b.price_label)}</span> ·
          <span class="${b.is_open_now ? "status-open" : "status-closed"}">
            ${b.is_open_now ? "Open Now" : "Closed"}
          </span>
          <span>(${escHtml(b.today_hours)})</span>
        </div>
        <p class="biz-desc">${escHtml(b.description)}</p>
        ${b.student_discount ? `<div class="discount-strip">🎓 ${escHtml(b.student_discount_text || "Student discount available")}</div>` : ""}
        ${promo ? `<div class="tag-chip" style="align-self:flex-start;background:var(--gold-soft);border-color:#f6d365;color:#92400e">🏷️ ${escHtml(promo.title)}${promo.promo_code ? ` · Code: <b>${escHtml(promo.promo_code)}</b>` : ""}</div>` : ""}
        <div class="tag-row">
          ${(b.tags || []).slice(0, 3).map((t) => `<span class="tag-chip">${escHtml(t)}</span>`).join("")}
        </div>
        <div class="biz-footer">
          <span class="distance-label">📍 ${b.distance_km} km · ${b.walk_minutes} min walk</span>
          <div class="card-actions">
            <button class="btn btn-ghost btn-sm" data-pin-focus="${b.id}">Map</button>
            <button class="btn btn-outline btn-sm" data-open-biz="${b.id}">Details</button>
          </div>
        </div>
      </div>
    </article>
  `;
}

function attachCardInteractions(container) {
  container.querySelectorAll("[data-open-biz]").forEach((el) => {
    el.addEventListener("click", () => openBusinessModal(Number(el.dataset.openBiz)));
  });
  container.querySelectorAll("[data-pin-focus]").forEach((el) => {
    el.addEventListener("click", () => {
      const id = Number(el.dataset.pinFocus);
      mapWidget.selectBusiness(id, true);
      highlightBusinessCard(id);
    });
  });
  container.querySelectorAll("[data-bookmark-id]").forEach((btn) => {
    btn.addEventListener("click", async (e) => {
      e.stopPropagation();
      await toggleBookmark(Number(btn.dataset.bookmarkId));
    });
  });
}

function renderBusinessGrid() {
  const grid = document.getElementById("businessGrid");
  const countEl = document.getElementById("resultsCountText");
  const originHint = document.getElementById("originHintText");
  if (!grid) return;

  if (countEl) {
    countEl.textContent = `Showing ${state.businesses.length} local business${state.businesses.length === 1 ? "" : "es"}`;
  }
  if (originHint) {
    originHint.textContent = `Distances from ${state.origin.label}`;
  }

  if (!state.businesses.length) {
    grid.innerHTML = `<div class="empty-state"><h3>No matching local businesses</h3><p>Try widening your distance radius or clearing active filters.</p></div>`;
    return;
  }

  grid.innerHTML = state.businesses.map(buildBusinessCardHtml).join("");
  attachCardInteractions(grid);
}

function highlightBusinessCard(id) {
  document.querySelectorAll(".biz-card").forEach((card) => {
    card.classList.toggle("highlighted", Number(card.dataset.cardId) === id);
  });
  const target = document.querySelector(`.biz-card[data-card-id="${id}"]`);
  target?.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

/* ==================== BUSINESS DETAIL MODAL + REVIEWS + PHOTO UPLOAD ==================== */
async function openBusinessModal(id) {
  state.activeBusinessId = id;
  const backdrop = document.getElementById("businessModalBackdrop");
  const body = document.getElementById("businessModalBody");
  backdrop?.classList.remove("hidden");
  body.innerHTML = `<div style="padding:40px;text-align:center">Loading profile...</div>`;

  try {
    const res = await API.get(`/api/businesses/${id}?lat=${state.origin.lat}&lng=${state.origin.lng}`);
    const b = res.business;
    renderBusinessModalContent(b);
  } catch (err) {
    body.innerHTML = `<div style="padding:32px;color:#b91c1c">${escHtml(err.message)}</div>`;
  }
}

function renderBusinessModalContent(b) {
  const body = document.getElementById("businessModalBody");
  const mapsDir = `https://www.google.com/maps/dir/?api=1&destination=${b.lat},${b.lng}`;
  const dayOrder = [
    ["mon", "Mon"], ["tue", "Tue"], ["wed", "Wed"], ["thu", "Thu"],
    ["fri", "Fri"], ["sat", "Sat"], ["sun", "Sun"],
  ];
  const hoursHtml = dayOrder
    .map(([k, lbl]) => {
      const slot = b.hours?.[k];
      const txt = slot ? `${slot.open} – ${slot.close}` : "Closed";
      return `<div style="display:flex;justify-content:space-between;font-size:12.5px"><span>${lbl}</span><span>${escHtml(txt)}</span></div>`;
    })
    .join("");

  const maxBreak = Math.max(1, ...(Object.values(b.rating_breakdown || {})));
  const breakdownHtml = [5, 4, 3, 2, 1]
    .map((star) => {
      const cnt = b.rating_breakdown?.[String(star)] || 0;
      const pct = Math.round((cnt / maxBreak) * 100);
      return `
        <div style="display:flex;align-items:center;gap:8px;font-size:12px">
          <span style="width:28px">${star}★</span>
          <div style="flex:1;height:8px;background:var(--surface-muted);border-radius:99px;overflow:hidden">
            <div style="width:${pct}%;height:100%;background:var(--gold)"></div>
          </div>
          <span style="width:22px;text-align:right;color:var(--ink-muted)">${cnt}</span>
        </div>
      `;
    })
    .join("");

  const canReply = state.user && (state.user.role === "admin" || state.user.id === b.owner_id);

  body.innerHTML = `
    <div class="detail-hero">
      <img src="${escHtml(b.cover_image)}" alt="${escHtml(b.name)}" />
    </div>
    <div class="detail-content">
      <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:16px;flex-wrap:wrap">
        <div>
          <div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:6px">
            ${b.is_verified ? '<span class="badge badge-verified">✓ Verified Local Business</span>' : ""}
            ${b.is_featured ? '<span class="badge badge-featured">★ Neighborhood Spotlight</span>' : ""}
            <span class="badge">${escHtml(b.category.toUpperCase())}</span>
          </div>
          <h2 style="font-family:var(--font-serif);font-size:28px;margin:0">${escHtml(b.name)}</h2>
          <p style="margin:4px 0 0;color:var(--ink-muted)">
            ${escHtml(b.subcategory)} · ${escHtml(b.price_label)} · ${escHtml(b.neighborhood)} ·
            <span class="${b.is_open_now ? "status-open" : "status-closed"}">${b.is_open_now ? "Open Now" : "Closed"}</span> (${escHtml(b.today_hours)})
          </p>
        </div>
        <div style="display:flex;gap:8px;align-items:center">
          <button class="btn btn-outline btn-sm" id="modalBookmarkBtn">
            ${b.is_bookmarked ? "♥ Saved" : "♡ Save"}
          </button>
          <a class="btn btn-primary btn-sm" href="${mapsDir}" target="_blank" rel="noopener">Directions ↗</a>
        </div>
      </div>

      <div class="detail-grid">
        <div>
          <p style="margin-top:0">${escHtml(b.description)}</p>
          ${b.student_discount ? `<div class="discount-strip" style="margin-bottom:14px">🎓 <b>Student Discount:</b> ${escHtml(b.student_discount_text)}</div>` : ""}

          ${(b.promotions || []).length ? `
            <h3 style="margin:14px 0 8px">Active Offers &amp; Updates</h3>
            ${b.promotions.map((p) => `
              <div class="info-box" style="margin-bottom:8px;background:var(--gold-soft);border-color:#f6d365">
                <strong>${escHtml(p.title)}</strong>
                <span>${escHtml(p.details)}</span>
                <small>${p.promo_code ? `Promo Code: <b>${escHtml(p.promo_code)}</b> · ` : ""}${p.expires_at ? `Valid thru ${escHtml(p.expires_at)}` : ""}</small>
              </div>
            `).join("")}
          ` : ""}

          ${(b.photos || []).length > 1 ? `
            <h3 style="margin:16px 0 8px">Community &amp; Storefront Photos</h3>
            <div class="review-photos">
              ${b.photos.map((ph) => `<img src="${escHtml(ph.url)}" alt="${escHtml(ph.caption)}" />`).join("")}
            </div>
          ` : ""}

          <h3 style="margin:18px 0 10px">Community Reviews (${b.review_count})</h3>
          <div class="info-box" style="margin-bottom:14px">
            <div style="display:flex;align-items:center;gap:18px;flex-wrap:wrap">
              <div style="text-align:center">
                <div style="font-size:32px;font-weight:700;font-family:var(--font-serif)">${b.review_count ? b.avg_rating.toFixed(1) : "—"}</div>
                <small style="color:var(--ink-muted)">out of 5.0</small>
              </div>
              <div style="flex:1;min-width:180px">${breakdownHtml}</div>
            </div>
          </div>

          <!-- Write Review Form -->
          <div class="info-box" style="margin-bottom:16px;background:#fff">
            <strong>Leave a Review &amp; Upload Photos</strong>
            ${state.user ? `
              <form id="reviewForm" class="stack-form">
                <div class="two-col">
                  <label>Rating
                    <select id="revRating">
                      <option value="5">5 ★ — Outstanding</option>
                      <option value="4">4 ★ — Very Good</option>
                      <option value="3">3 ★ — Solid</option>
                      <option value="2">2 ★ — Needs Work</option>
                      <option value="1">1 ★ — Poor</option>
                    </select>
                  </label>
                  <label>Headline
                    <input type="text" id="revTitle" placeholder="Short summary..." />
                  </label>
                </div>
                <label>Your Experience *
                  <textarea id="revComment" rows="2" required placeholder="Share tips on hours, Wi-Fi, student discounts, or favorite items..."></textarea>
                </label>
                <div class="two-col">
                  <label>Quick Tags (comma-separated)
                    <input type="text" id="revTags" placeholder="Fast Wi-Fi, Friendly Staff" />
                  </label>
                  <label>Upload Photos (up to 3)
                    <input type="file" id="revPhotosInput" accept="image/*" multiple />
                  </label>
                </div>
                <button type="submit" class="btn btn-primary btn-sm" style="align-self:flex-start">Post Review</button>
              </form>
            ` : `
              <p style="margin:4px 0;color:var(--ink-muted)">Sign in to rate this spot, upload photos, and share tips with neighbors.</p>
              <button class="btn btn-outline btn-sm" id="revLoginPromptBtn" style="align-self:flex-start">Sign In to Review</button>
            `}
          </div>

          <div id="reviewsList">
            ${(b.reviews || []).length ? b.reviews.map((rv) => `
              <div class="review-card">
                <div style="display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap">
                  <div>
                    <strong>${escHtml(rv.user_name)}</strong>
                    ${rv.user_affiliation ? `<small style="color:var(--ink-muted)"> · ${escHtml(rv.user_affiliation)}</small>` : ""}
                  </div>
                  <span style="color:var(--gold);font-weight:700">${"★".repeat(rv.rating)}${"☆".repeat(5 - rv.rating)}</span>
                </div>
                ${rv.title ? `<div style="font-weight:700;margin-top:4px">${escHtml(rv.title)}</div>` : ""}
                <p style="margin:4px 0 6px">${escHtml(rv.comment)}</p>
                ${(rv.tags || []).length ? `<div class="tag-row" style="margin-bottom:6px">${rv.tags.map((t) => `<span class="tag-chip">${escHtml(t)}</span>`).join("")}</div>` : ""}
                ${(rv.photos || []).length ? `
                  <div class="review-photos">
                    ${rv.photos.map((p) => `<img src="${escHtml(p.url)}" alt="Review photo" />`).join("")}
                  </div>
                ` : ""}
                ${rv.owner_reply ? `
                  <div class="owner-reply-box">
                    <strong>Owner Response</strong> · <small>${escHtml(rv.owner_replied_at || "")}</small>
                    <div>${escHtml(rv.owner_reply)}</div>
                  </div>
                ` : canReply ? `
                  <div style="margin-top:8px;display:flex;gap:6px">
                    <input type="text" class="reply-input" data-reply-input="${rv.id}" placeholder="Write owner reply..." style="flex:1;padding:6px 8px;border:1px solid var(--border);border-radius:6px" />
                    <button class="btn btn-outline btn-sm" data-send-reply="${rv.id}">Reply</button>
                  </div>
                ` : ""}
                <div style="margin-top:8px">
                  <button class="btn btn-ghost btn-sm" data-helpful-id="${rv.id}">👍 Helpful (${rv.helpful_count})</button>
                </div>
              </div>
            `).join("") : '<p style="color:var(--ink-muted)">No reviews yet — be the first to leave one!</p>'}
          </div>
        </div>

        <!-- Right Contact & Hours Column -->
        <div style="display:flex;flex-direction:column;gap:14px">
          <div class="info-box">
            <strong>Location &amp; Contact</strong>
            <div>📍 ${escHtml(b.address)}</div>
            <div style="color:var(--ink-muted)">🚶 ${b.distance_km} km (${b.walk_minutes} min walk from ${escHtml(state.origin.label)})</div>
            ${b.phone ? `<div>📞 <a href="tel:${escHtml(b.phone)}">${escHtml(b.phone)}</a></div>` : ""}
            ${b.email ? `<div>✉️ <a href="mailto:${escHtml(b.email)}">${escHtml(b.email)}</a></div>` : ""}
            ${b.website ? `<div>🌐 <a href="${escHtml(b.website)}" target="_blank" rel="noopener">Visit Website ↗</a></div>` : ""}
            <div class="social-links">
              ${b.instagram ? `<span class="social-pill">IG: ${escHtml(b.instagram)}</span>` : ""}
              ${b.tiktok ? `<span class="social-pill">TikTok: ${escHtml(b.tiktok)}</span>` : ""}
              ${b.facebook ? `<span class="social-pill">FB: ${escHtml(b.facebook)}</span>` : ""}
            </div>
          </div>

          <div class="info-box">
            <strong>Weekly Hours</strong>
            ${hoursHtml}
          </div>

          ${(b.events || []).length ? `
            <div class="info-box">
              <strong>Upcoming Hosted Events</strong>
              ${b.events.map((ev) => `
                <div style="padding-top:6px;border-top:1px solid var(--border)">
                  <strong>${escHtml(ev.title)}</strong>
                  <div style="font-size:12px;color:var(--ink-muted)">${escHtml(ev.event_date)} · ${escHtml(ev.start_time)}</div>
                </div>
              `).join("")}
            </div>
          ` : ""}
        </div>
      </div>
    </div>
  `;

  document.getElementById("modalBookmarkBtn")?.addEventListener("click", async () => {
    const saved = await toggleBookmark(b.id);
    if (saved !== null) {
      document.getElementById("modalBookmarkBtn").textContent = saved ? "♥ Saved" : "♡ Save";
    }
  });

  document.getElementById("revLoginPromptBtn")?.addEventListener("click", () => {
    openAuthModal();
  });

  document.getElementById("reviewForm")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const files = Array.from(document.getElementById("revPhotosInput")?.files || []).slice(0, 3);
    const photos = [];
    for (const f of files) {
      photos.push({ filename: f.name, data_url: await fileToDataUrl(f), caption: "Customer photo" });
    }
    try {
      await API.post(`/api/businesses/${b.id}/reviews`, {
        rating: Number(document.getElementById("revRating").value),
        title: document.getElementById("revTitle").value.trim(),
        comment: document.getElementById("revComment").value.trim(),
        tags: document.getElementById("revTags").value.trim(),
        photos,
      });
      showToast("Review published! Thank you for helping neighbors.");
      await openBusinessModal(b.id);
      await fetchBusinesses();
    } catch (err) {
      showToast(err.message, true);
    }
  });

  body.querySelectorAll("[data-helpful-id]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        const res = await API.post(`/api/reviews/${btn.dataset.helpfulId}/helpful`);
        btn.textContent = `👍 Helpful (${res.helpful_count})`;
      } catch (err) {
        showToast(err.message, true);
      }
    });
  });

  body.querySelectorAll("[data-send-reply]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = btn.dataset.sendReply;
      const input = body.querySelector(`[data-reply-input="${id}"]`);
      const reply = input?.value.trim();
      if (!reply) return;
      try {
        await API.post(`/api/reviews/${id}/reply`, { reply });
        showToast("Owner reply posted.");
        await openBusinessModal(b.id);
      } catch (err) {
        showToast(err.message, true);
      }
    });
  });
}

/* ==================== BOOKMARKS ==================== */
async function toggleBookmark(businessId) {
  if (!state.user) {
    showToast("Sign in to save favorite places.", true);
    openAuthModal();
    return null;
  }
  try {
    const res = await API.post(`/api/bookmarks/${businessId}`);
    await fetchBusinesses();
    await refreshBookmarks();
    if (state.view === "saved") renderSaved();
    showToast(res.is_bookmarked ? "Saved to your shortlist." : "Removed from saved spots.");
    return res.is_bookmarked;
  } catch (err) {
    showToast(err.message, true);
    return null;
  }
}

async function refreshBookmarks() {
  if (!state.user) {
    state.bookmarks = [];
  } else {
    const res = await API.get("/api/bookmarks");
    state.bookmarks = res.businesses || [];
  }
  const badge = document.getElementById("savedNavBadge");
  if (badge) badge.textContent = String(state.bookmarks.length);
}

function renderSaved() {
  const grid = document.getElementById("savedGrid");
  if (!grid) return;
  if (!state.user) {
    grid.innerHTML = `<div class="empty-state"><h3>Sign in to see your saved local spots</h3><p>Save late-night cafes, repair shops, and student perks in one shortlist.</p><button class="btn btn-primary" onclick="openAuthModal()">Sign In</button></div>`;
    return;
  }
  if (!state.bookmarks.length) {
    grid.innerHTML = `<div class="empty-state"><h3>No saved places yet</h3><p>Tap the heart icon on any business card to bookmark it here.</p></div>`;
    return;
  }
  grid.innerHTML = state.bookmarks.map(buildBusinessCardHtml).join("");
  attachCardInteractions(grid);
}

/* ==================== EVENTS CALENDAR ==================== */
function updateEventBadge() {
  const badge = document.getElementById("eventsNavBadge");
  if (badge) badge.textContent = String(state.events.length);
}

function bindEventFormModal() {
  document.getElementById("eventCategoryFilter")?.addEventListener("change", () => renderEvents());
  document.getElementById("openCreateEventBtn")?.addEventListener("click", () => {
    const sel = document.getElementById("evBusinessId");
    if (sel) {
      sel.innerHTML = `<option value="">Community Venue (No specific listing)</option>` +
        state.allBusinesses.map((b) => `<option value="${b.id}">${escHtml(b.name)}</option>`).join("");
    }
    document.getElementById("eventFormModalBackdrop")?.classList.remove("hidden");
  });

  document.getElementById("eventForm")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const errEl = document.getElementById("evFormError");
    errEl.classList.add("hidden");
    try {
      await API.post("/api/events", {
        title: document.getElementById("evTitle").value.trim(),
        category: document.getElementById("evCategory").value,
        business_id: document.getElementById("evBusinessId").value || null,
        event_date: document.getElementById("evDate").value,
        start_time: document.getElementById("evStartTime").value,
        location_name: document.getElementById("evLocation").value.trim(),
        address: document.getElementById("evAddress").value.trim(),
        student_perk: document.getElementById("evPerk").value.trim(),
        description: document.getElementById("evDescription").value.trim(),
      });
      document.getElementById("eventFormModalBackdrop").classList.add("hidden");
      document.getElementById("eventForm").reset();
      const evRes = await API.get("/api/events");
      state.events = evRes.events || [];
      updateEventBadge();
      renderEvents();
      showToast("Community event published!");
    } catch (err) {
      errEl.textContent = err.message;
      errEl.classList.remove("hidden");
    }
  });
}

function renderEvents() {
  const grid = document.getElementById("eventsGrid");
  const filterCat = document.getElementById("eventCategoryFilter")?.value || "all";
  const createBtn = document.getElementById("openCreateEventBtn");
  if (createBtn) {
    createBtn.classList.toggle("hidden", !(state.user && (state.user.role === "owner" || state.user.role === "admin")));
  }
  if (!grid) return;

  const list = state.events.filter((ev) => filterCat === "all" || ev.category === filterCat);
  if (!list.length) {
    grid.innerHTML = `<div class="empty-state"><h3>No events in this category</h3></div>`;
    return;
  }

  const months = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"];
  grid.innerHTML = list
    .map((ev) => {
      const parts = (ev.event_date || "2026-12-09").split("-");
      const mon = months[Math.max(0, Number(parts[1]) - 1)] || "DEC";
      const day = parts[2] || "01";
      return `
        <article class="event-card">
          <div class="event-top">
            <div class="event-date-box">
              <span>${mon}</span>
              <strong>${day}</strong>
            </div>
            <div>
              <span class="badge" style="margin-bottom:4px;display:inline-block">${escHtml(ev.category.toUpperCase())}</span>
              <h3 style="margin:0;font-size:16px">${escHtml(ev.title)}</h3>
              <small style="color:var(--ink-muted)">🕒 ${escHtml(ev.start_time)} – ${escHtml(ev.end_time)} · 📍 ${escHtml(ev.location_name)}</small>
            </div>
          </div>
          <div class="event-body">
            <p style="margin:0;font-size:13.5px">${escHtml(ev.description)}</p>
            ${ev.student_perk ? `<div class="discount-strip">🎓 ${escHtml(ev.student_perk)}</div>` : ""}
            <div class="event-footer">
              <span style="font-size:12.5px;color:var(--ink-muted)"><b>${ev.rsvp_count}</b> neighbors going</span>
              <div style="display:flex;gap:6px">
                ${ev.business_id ? `<button class="btn btn-ghost btn-sm" data-ev-biz="${ev.business_id}">Host Profile</button>` : ""}
                <button class="btn ${ev.user_rsvped ? "btn-primary" : "btn-outline"} btn-sm" data-ev-rsvp="${ev.id}">
                  ${ev.user_rsvped ? "✓ Going" : "RSVP"}
                </button>
              </div>
            </div>
          </div>
        </article>
      `;
    })
    .join("");

  grid.querySelectorAll("[data-ev-biz]").forEach((btn) => {
    btn.addEventListener("click", () => openBusinessModal(Number(btn.dataset.evBiz)));
  });
  grid.querySelectorAll("[data-ev-rsvp]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      if (!state.user) {
        showToast("Sign in to RSVP to local events.", true);
        openAuthModal();
        return;
      }
      try {
        const res = await API.post(`/api/events/${btn.dataset.evRsvp}/rsvp`);
        const ev = state.events.find((x) => x.id === res.event_id);
        if (ev) {
          ev.user_rsvped = res.user_rsvped;
          ev.rsvp_count = res.rsvp_count;
        }
        renderEvents();
        showToast(res.user_rsvped ? "RSVP confirmed!" : "RSVP cancelled.");
      } catch (err) {
        showToast(err.message, true);
      }
    });
  });
}

/* ==================== OWNER / ADMIN DASHBOARD ==================== */
async function loadOwnerDashboard() {
  const container = document.getElementById("dashboardContent");
  const addBtn = document.getElementById("addBusinessBtn");
  if (!container) return;

  if (!state.user || (state.user.role !== "owner" && state.user.role !== "admin")) {
    addBtn?.classList.add("hidden");
    container.innerHTML = `
      <div class="empty-state">
        <h3>Business Owner or Admin Account Required</h3>
        <p>Sign in with a Business Owner or Admin account (or use the 1-click Demo Owner / Admin sign-in) to manage listings, post special offers, verify businesses, and reply to customer reviews.</p>
        <button class="btn btn-primary" onclick="openAuthModal()">Sign In / Switch Role</button>
      </div>
    `;
    return;
  }

  addBtn?.classList.remove("hidden");
  container.innerHTML = `<div class="dash-panel">Loading dashboard metrics...</div>`;

  try {
    const data = await API.get("/api/owner/dashboard");
    const s = data.summary;
    const isAdmin = state.user.role === "admin";

    container.innerHTML = `
      <div class="kpi-grid">
        <div class="kpi-card"><small>Managed Listings</small><strong>${s.listing_count}</strong></div>
        <div class="kpi-card"><small>Total Profile Views</small><strong>${s.total_views}</strong></div>
        <div class="kpi-card"><small>Community Reviews</small><strong>${s.total_reviews}</strong></div>
        <div class="kpi-card"><small>Average Rating</small><strong>${s.avg_rating || "—"} ★</strong></div>
        <div class="kpi-card"><small>Reviews Awaiting Reply</small><strong>${s.pending_replies}</strong></div>
      </div>

      <div class="dash-panel">
        <h3>${isAdmin ? "All Directory Listings (Admin Moderation)" : "Your Business Profiles"}</h3>
        ${(data.businesses || []).length ? data.businesses.map((b) => `
          <div class="dash-biz-row">
            <div>
              <strong>${escHtml(b.name)}</strong>
              <span class="badge" style="margin-left:6px">${escHtml(b.category)}</span>
              ${b.is_verified ? '<span class="badge badge-verified">✓ Verified</span>' : '<span class="badge">Pending Verify</span>'}
              ${b.is_featured ? '<span class="badge badge-featured">★ Featured</span>' : ""}
              <div style="font-size:12.5px;color:var(--ink-muted)">
                ${escHtml(b.address)} · ${b.view_count} views · ${b.review_count} reviews · ${(b.promotions || []).length} active promos
              </div>
            </div>
            <div style="display:flex;gap:6px;flex-wrap:wrap">
              <button class="btn btn-outline btn-sm" data-dash-edit="${b.id}">Edit Profile</button>
              <button class="btn btn-outline btn-sm" data-dash-promo="${b.id}">+ Offer / Promo</button>
              <button class="btn btn-outline btn-sm" data-dash-feature="${b.id}" data-val="${b.is_featured ? 0 : 1}">
                ${b.is_featured ? "Unfeature" : "★ Promote"}
              </button>
              ${isAdmin ? `
                <button class="btn btn-outline btn-sm" data-dash-verify="${b.id}" data-val="${b.is_verified ? 0 : 1}">
                  ${b.is_verified ? "Unverify" : "✓ Verify"}
                </button>
              ` : ""}
            </div>
          </div>
        `).join("") : `<p style="color:var(--ink-muted)">You have not listed a business yet. Click "+ Add Business Listing" above.</p>`}
      </div>

      <div class="dash-panel">
        <h3>Recent Customer Reviews &amp; Replies</h3>
        ${(data.recent_reviews || []).length ? data.recent_reviews.map((rv) => `
          <div class="review-card">
            <div style="display:flex;justify-content:space-between;gap:8px">
              <strong>${escHtml(rv.business_name)} — ${escHtml(rv.user_name)}</strong>
              <span style="color:var(--gold);font-weight:700">${"★".repeat(rv.rating)}</span>
            </div>
            <p style="margin:4px 0">${escHtml(rv.comment)}</p>
            ${rv.owner_reply ? `
              <div class="owner-reply-box"><strong>Your Reply:</strong> ${escHtml(rv.owner_reply)}</div>
            ` : `
              <div style="display:flex;gap:8px;margin-top:8px">
                <input type="text" data-dash-reply-input="${rv.id}" placeholder="Respond to ${escHtml(rv.user_name)}..." style="flex:1;padding:7px 10px;border:1px solid var(--border);border-radius:8px" />
                <button class="btn btn-primary btn-sm" data-dash-reply-btn="${rv.id}">Send Reply</button>
              </div>
            `}
          </div>
        `).join("") : `<p style="color:var(--ink-muted)">No customer reviews yet.</p>`}
      </div>
    `;

    container.querySelectorAll("[data-dash-edit]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const b = data.businesses.find((x) => x.id === Number(btn.dataset.dashEdit));
        if (b) openBusinessFormModal(b);
      });
    });

    container.querySelectorAll("[data-dash-promo]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const bId = Number(btn.dataset.dashPromo);
        const title = prompt("Promotion title (e.g. '15% Off Late-Night Coffee'):");
        if (!title) return;
        const details = prompt("Promotion details:", "Valid with Student ID after 8 PM.");
        if (!details) return;
        const promo_code = prompt("Optional promo code (e.g. FINALS15):", "") || "";
        try {
          await API.post(`/api/businesses/${bId}/promotions`, {
            title, details, promo_code, badge_text: "Special Offer", is_student_only: true,
          });
          showToast("Promotion published!");
          await fetchBusinesses(true);
          loadOwnerDashboard();
        } catch (err) {
          showToast(err.message, true);
        }
      });
    });

    container.querySelectorAll("[data-dash-feature]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          await API.patch(`/api/businesses/${btn.dataset.dashFeature}/admin`, {
            is_featured: btn.dataset.val === "1",
          });
          showToast("Spotlight promotion updated.");
          await fetchBusinesses(true);
          loadOwnerDashboard();
        } catch (err) {
          showToast(err.message, true);
        }
      });
    });

    container.querySelectorAll("[data-dash-verify]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          await API.patch(`/api/businesses/${btn.dataset.dashVerify}/admin`, {
            is_verified: btn.dataset.val === "1",
          });
          showToast("Verification status updated.");
          await fetchBusinesses(true);
          loadOwnerDashboard();
        } catch (err) {
          showToast(err.message, true);
        }
      });
    });

    container.querySelectorAll("[data-dash-reply-btn]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = btn.dataset.dashReplyBtn;
        const reply = container.querySelector(`[data-dash-reply-input="${id}"]`)?.value.trim();
        if (!reply) return;
        try {
          await API.post(`/api/reviews/${id}/reply`, { reply });
          showToast("Reply posted!");
          loadOwnerDashboard();
        } catch (err) {
          showToast(err.message, true);
        }
      });
    });
  } catch (err) {
    container.innerHTML = `<div class="form-error">${escHtml(err.message)}</div>`;
  }
}

/* ==================== CREATE / EDIT BUSINESS FORM MODAL ==================== */
function bindBusinessFormModal() {
  document.getElementById("addBusinessBtn")?.addEventListener("click", () => openBusinessFormModal(null));
  document.getElementById("bizForm")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const errEl = document.getElementById("bizFormError");
    errEl.classList.add("hidden");

    const editId = document.getElementById("bizEditId").value;
    const openT = document.getElementById("bizOpenTime").value || "09:00";
    const closeT = document.getElementById("bizCloseTime").value || "21:00";
    const hours = {};
    ["mon", "tue", "wed", "thu", "fri", "sat", "sun"].forEach((d) => {
      hours[d] = { open: openT, close: closeT };
    });

    let cover_image = "";
    const fileInput = document.getElementById("bizCoverFile");
    if (fileInput?.files?.length) {
      cover_image = await fileToDataUrl(fileInput.files[0]);
    }

    const payload = {
      name: document.getElementById("bizName").value.trim(),
      category: document.getElementById("bizCategory").value,
      subcategory: document.getElementById("bizSubcategory").value.trim(),
      price_tier: Number(document.getElementById("bizPrice").value),
      description: document.getElementById("bizDescription").value.trim(),
      address: document.getElementById("bizAddress").value.trim(),
      neighborhood: document.getElementById("bizNeighborhood").value.trim(),
      lat: Number(document.getElementById("bizLat").value),
      lng: Number(document.getElementById("bizLng").value),
      phone: document.getElementById("bizPhone").value.trim(),
      email: document.getElementById("bizEmail").value.trim(),
      website: document.getElementById("bizWebsite").value.trim(),
      instagram: document.getElementById("bizInstagram").value.trim(),
      hours,
      student_discount: document.getElementById("bizStudentDiscount").checked,
      student_discount_text: document.getElementById("bizStudentText").value.trim(),
      tags: document.getElementById("bizTags").value.trim(),
    };
    if (cover_image) payload.cover_image = cover_image;

    try {
      if (editId) {
        await API.put(`/api/businesses/${editId}`, payload);
        showToast("Business profile updated!");
      } else {
        await API.post("/api/businesses", payload);
        showToast("New business listing created!");
      }
      document.getElementById("bizFormModalBackdrop").classList.add("hidden");
      await fetchBusinesses(true);
      loadOwnerDashboard();
    } catch (err) {
      errEl.textContent = err.message;
      errEl.classList.remove("hidden");
    }
  });
}

function openBusinessFormModal(biz) {
  document.getElementById("bizFormTitle").textContent = biz ? `Edit: ${biz.name}` : "Add Local Business";
  document.getElementById("bizEditId").value = biz ? biz.id : "";
  document.getElementById("bizName").value = biz?.name || "";
  document.getElementById("bizCategory").value = biz?.category || "food";
  document.getElementById("bizSubcategory").value = biz?.subcategory || "";
  document.getElementById("bizPrice").value = String(biz?.price_tier || 2);
  document.getElementById("bizDescription").value = biz?.description || "";
  document.getElementById("bizAddress").value = biz?.address || "";
  document.getElementById("bizNeighborhood").value = biz?.neighborhood || "R.S. Puram";
  document.getElementById("bizLat").value = biz?.lat ?? 11.0168;
  document.getElementById("bizLng").value = biz?.lng ?? 76.9558;
  document.getElementById("bizPhone").value = biz?.phone || "";
  document.getElementById("bizEmail").value = biz?.email || "";
  document.getElementById("bizWebsite").value = biz?.website || "";
  document.getElementById("bizInstagram").value = biz?.instagram || "";
  document.getElementById("bizOpenTime").value = biz?.hours?.mon?.open || "09:00";
  document.getElementById("bizCloseTime").value = biz?.hours?.mon?.close || "22:00";
  document.getElementById("bizStudentDiscount").checked = Boolean(biz?.student_discount);
  document.getElementById("bizStudentText").value = biz?.student_discount_text || "";
  document.getElementById("bizTags").value = (biz?.tags || []).join(", ");
  document.getElementById("bizCoverFile").value = "";
  document.getElementById("bizFormError").classList.add("hidden");
  document.getElementById("bizFormModalBackdrop").classList.remove("hidden");
}

/* ==================== AUTHENTICATION ==================== */
function openAuthModal() {
  document.getElementById("authError")?.classList.add("hidden");
  document.getElementById("authModalBackdrop")?.classList.remove("hidden");
}

function bindAuthModal() {
  document.getElementById("openAuthBtn")?.addEventListener("click", openAuthModal);

  document.querySelectorAll(".auth-tab").forEach((tab) => {
    tab.addEventListener("click", () => {
      state.authMode = tab.dataset.authMode;
      document.querySelectorAll(".auth-tab").forEach((t) => t.classList.toggle("active", t === tab));
      document.getElementById("registerFields")?.classList.toggle("hidden", state.authMode === "login");
      document.getElementById("authSubmitBtn").textContent = state.authMode === "login" ? "Sign In" : "Create Account";
      document.getElementById("authError")?.classList.add("hidden");
    });
  });

  document.getElementById("authForm")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const errEl = document.getElementById("authError");
    errEl.classList.add("hidden");
    const email = document.getElementById("authEmail").value.trim();
    const password = document.getElementById("authPassword").value;

    try {
      let res;
      if (state.authMode === "login") {
        res = await API.post("/api/auth/login", { email, password });
      } else {
        res = await API.post("/api/auth/register", {
          name: document.getElementById("authName").value.trim(),
          role: document.getElementById("authRole").value,
          campus_affiliation: document.getElementById("authAffiliation").value.trim(),
          email,
          password,
        });
      }
      state.user = res.user;
      document.getElementById("authModalBackdrop").classList.add("hidden");
      await onAuthChanged();
      showToast(`Signed in as ${res.user.name}`);
    } catch (err) {
      errEl.textContent = err.message;
      errEl.classList.remove("hidden");
    }
  });
}

function renderDemoAccounts() {
  const wrap = document.getElementById("demoAccountsList");
  if (!wrap) return;
  const accounts = state.config?.demo_accounts || [];
  wrap.innerHTML = accounts
    .map(
      (a, idx) => `<button type="button" class="btn btn-outline btn-sm" data-demo-idx="${idx}">${escHtml(a.label)}</button>`
    )
    .join("");
  wrap.querySelectorAll("[data-demo-idx]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const acc = accounts[Number(btn.dataset.demoIdx)];
      try {
        const res = await API.post("/api/auth/login", { email: acc.email, password: acc.password });
        state.user = res.user;
        document.getElementById("authModalBackdrop").classList.add("hidden");
        await onAuthChanged();
        showToast(`Signed in as ${res.user.name} (${res.user.role})`);
      } catch (err) {
        showToast(err.message, true);
      }
    });
  });
}

async function onAuthChanged() {
  updateAuthUI();
  await fetchBusinesses();
  await refreshBookmarks();
  const evRes = await API.get("/api/events");
  state.events = evRes.events || [];
  renderEvents();
  if (state.view === "saved") renderSaved();
  if (state.view === "dashboard") loadOwnerDashboard();
}

function updateAuthUI() {
  const area = document.getElementById("authArea");
  if (!area) return;
  if (!state.user) {
    area.innerHTML = `<button class="btn btn-primary btn-sm" id="openAuthBtn">Sign In</button>`;
    document.getElementById("openAuthBtn")?.addEventListener("click", openAuthModal);
    return;
  }
  const initials = state.user.name
    .split(" ")
    .map((w) => w[0])
    .join("")
    .slice(0, 2)
    .toUpperCase();
  area.innerHTML = `
    <div class="user-chip">
      <span class="user-avatar">${escHtml(initials)}</span>
      <span class="user-chip-info">
        <strong>${escHtml(state.user.name)}</strong>
        <small>${escHtml(state.user.role)}</small>
      </span>
      <button class="btn btn-ghost btn-sm" id="logoutBtn" style="padding:3px 8px">Sign Out</button>
    </div>
  `;
  document.getElementById("logoutBtn")?.addEventListener("click", async () => {
    await API.post("/api/auth/logout");
    state.user = null;
    await onAuthChanged();
    showToast("Signed out.");
  });
}
