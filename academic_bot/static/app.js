(() => {
  const $ = (id) => document.getElementById(id);

  const ACAD_SOURCES = [
    { id: "openalex", label: "OpenAlex" },
    { id: "orcid", label: "ORCID" },
    { id: "arxiv", label: "arXiv" },
    { id: "pubmed", label: "PubMed" },
    { id: "europepmc", label: "EuropePMC" },
    { id: "openreview", label: "OpenReview" },
    { id: "hal", label: "HAL EU" },
    { id: "github", label: "GitHub" },
    { id: "web_search", label: "Uni Pages" },
  ];

  const BIZ_SOURCES = [
    { id: "yc_directory", label: "YC Directory" },
    { id: "hn_yc", label: "HN Startups" },
    { id: "github_orgs", label: "GitHub Orgs" },
    { id: "openalex_companies", label: "OpenAlex Corp" },
    { id: "gleif", label: "GLEIF Registry" },
    { id: "sec_edgar", label: "SEC EDGAR" },
    { id: "optional_paid", label: "Company Crawl" },
  ];

  const state = {
    route: window.location.pathname || "/",
    mode: "academic",
    subtab: "discover",
    results: [],
    selectedIndices: new Set(),
    quickFilter: "all",
    sourceFilter: "",
    sourceStats: {},
    authRequired: false,
    token: localStorage.getItem("scholarscout_token") || "",
    user: null,
    authMode: "login",
    savedLeads: [],
    jobs: [],
    pollTimer: null,
    prototypes: [],
    activeProtoId: "",
    heroMode: "academic",
    plannedPayload: null,
  };

  function esc(v) {
    return String(v ?? "").replace(/[&<>"']/g, (m) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[m]));
  }

  function cleanHost(u) {
    try {
      const p = new URL(u);
      return p.hostname.replace(/^www\./, "") + (p.pathname.length > 1 ? p.pathname.slice(0, 26) : "");
    } catch {
      return String(u || "").slice(0, 42);
    }
  }

  function getAuthHeaders(extra = {}) {
    const h = { ...extra };
    if (state.token) h["Authorization"] = `Bearer ${state.token}`;
    return h;
  }

  async function apiFetch(url, opts = {}) {
    const headers = getAuthHeaders(opts.headers || {});
    const res = await fetch(url, { ...opts, headers });
    if (res.status === 401) {
      state.token = "";
      state.user = null;
      localStorage.removeItem("scholarscout_token");
      updateAuthUI();
      if (state.route === "/workspace") renderWorkspaceGate();
    }
    return res;
  }

  // ---------------- ROUTER ----------------
  function normalizeRoute(path) {
    const clean = (path || "/").replace(/\/+$/, "") || "/";
    if (clean === "/register") return "/register";
    const allowed = new Set([
      "/", "/workspace", "/how-to-use", "/how-to-use/dashboard",
      "/how-to-use/prototypes", "/how-to-use/setup", "/login", "/register",
    ]);
    return allowed.has(clean) ? clean : "/";
  }

  function navigate(path, push = true) {
    const urlObj = new URL(path, window.location.origin);
    const route = normalizeRoute(urlObj.pathname);
    state.route = route;
    if (push) window.history.pushState({}, "", urlObj.pathname + urlObj.search);

    document.querySelectorAll(".route-view").forEach((el) => el.classList.add("hidden"));
    if (route === "/") $("landingView").classList.remove("hidden");
    else if (route === "/workspace") {
      $("workspaceView").classList.remove("hidden");
      renderWorkspaceGate();
    } else if (route === "/how-to-use") $("howToUseView").classList.remove("hidden");
    else if (route === "/how-to-use/dashboard") $("guideDashboardView").classList.remove("hidden");
    else if (route === "/how-to-use/prototypes") {
      $("prototypesView").classList.remove("hidden");
      loadPrototypes();
    } else if (route === "/how-to-use/setup") $("setupView").classList.remove("hidden");
    else if (route === "/login" || route === "/register") {
      $("authView").classList.remove("hidden");
      setAuthPageMode(route === "/register" ? "register" : "login");
    }

    $("navOverview")?.classList.toggle("active", route === "/");
    $("navWorkspace")?.classList.toggle("active", route === "/workspace");
    $("navHowTo")?.classList.toggle("active", route.startsWith("/how-to-use"));
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  document.addEventListener("click", (e) => {
    const link = e.target.closest("a[data-route]");
    if (!link) return;
    if (e.metaKey || e.ctrlKey || e.shiftKey) return;
    e.preventDefault();
    navigate(link.getAttribute("href"));
  });

  window.addEventListener("popstate", () => navigate(window.location.pathname + window.location.search, false));

  // ---------------- HERO SIMULATOR ----------------
  const HERO_DATA = {
    academic: {
      fanout: "9 Academic APIs",
      rows: [
        { name: "Wes Gurnee", sub: "PhD Student · MIT CSAIL", src: "arxiv.org/html/2401.12181", email: "wesg@mit.edu", status: "Valid · MX OK", badge: "badge-emerald" },
        { name: "Hector Kohler", sub: "PhD Student · INRIA (France)", src: "arxiv.org/abs/2503.08322", email: "hector.kohler@inria.fr", status: "Valid · MX OK", badge: "badge-emerald" },
        { name: "Shashata Sawmya", sub: "Graduate Research Assistant · MIT", src: "doi.org/10.1101/2025.11.19", email: "", status: "Email unlisted (blank)", badge: "badge-neutral" },
      ],
    },
    business: {
      fanout: "7 B2B Sources",
      rows: [
        { name: "Sarah Jenkins", sub: "Co-Founder & CEO · Acme Cloud AI", src: "acmecloud.ai/team", email: "sarah@acmecloud.ai", status: "Verified · Public + MX", badge: "badge-emerald" },
        { name: "Marcus Lindqvist", sub: "CTO & Co-Founder · NordCloud", src: "github.com/nordcloud-io", email: "marcus@nordcloud.io", status: "Valid · MX OK", badge: "badge-emerald" },
        { name: "Devon Patel", sub: "Founder · VectorForge Labs", src: "ycombinator.com/companies", email: "", status: "Email unlisted (blank)", badge: "badge-neutral" },
      ],
    },
  };

  function renderHeroPreview(animate = false) {
    const cfg = HERO_DATA[state.heroMode];
    $("heroFanoutLbl").textContent = cfg.fanout;
    $("heroAcadTab").classList.toggle("active", state.heroMode === "academic");
    $("heroBizTab").classList.toggle("active", state.heroMode === "business");

    const rowsEl = $("heroPreviewRows");
    rowsEl.innerHTML = cfg.rows.map((r, i) => `
      <div class="preview-row ${animate ? "reveal-in" : ""}" style="${animate ? `animation-delay:${i * 90}ms` : ""}">
        <div>
          <h4>${esc(r.name)}</h4>
          <p>${esc(r.sub)}</p>
          <div class="preview-source">${esc(r.src)}</div>
        </div>
        <div style="text-align:right">
          ${r.email ? `<div class="email-chip">${esc(r.email)}</div>` : ""}
          <div style="margin-top:4px"><span class="badge ${r.badge}">${esc(r.status)}</span></div>
        </div>
      </div>
    `).join("");
  }

  async function runHeroSimulation() {
    const steps = Array.from(document.querySelectorAll("#heroMiniPipe .mini-pipe-step"));
    const badge = $("heroSimBadge");
    badge.className = "badge badge-blue";
    badge.textContent = "Running Pipeline...";
    steps.forEach((s) => s.classList.remove("done", "active"));
    for (let i = 0; i < steps.length; i++) {
      steps[i].classList.add("active");
      await new Promise((r) => setTimeout(r, 280));
      steps[i].classList.remove("active");
      steps[i].classList.add("done");
    }
    badge.className = "badge badge-emerald";
    badge.textContent = "Verified";
    renderHeroPreview(true);
  }

  // ---------------- PROTOTYPES PAGE ----------------
  async function loadPrototypes() {
    if (state.prototypes.length) {
      renderPrototypeCards();
      return;
    }
    try {
      const res = await fetch("/api/prototypes");
      const data = await res.json();
      state.prototypes = data.prototypes || [];
      if (state.prototypes.length && !state.activeProtoId) state.activeProtoId = state.prototypes[0].id;
      renderPrototypeCards();
      renderPrototypeInspector();
    } catch {
      $("prototypeCardsGrid").innerHTML = '<div class="card">Failed to load prototypes.</div>';
    }
  }

  function renderPrototypeCards() {
    const grid = $("prototypeCardsGrid");
    grid.innerHTML = state.prototypes.map((p) => `
      <div class="card interactive" style="cursor:pointer; ${p.id === state.activeProtoId ? "border-color:var(--accent); box-shadow:var(--shadow-card);" : ""}" data-proto-id="${esc(p.id)}">
        <span class="badge ${p.mode === "academic" ? "badge-blue" : "badge-emerald"}" style="margin-bottom:8px">${esc(p.badge)}</span>
        <h3>${esc(p.title)}</h3>
        <p>${esc(p.summary)}</p>
        <div class="mono" style="font-size:11.5px; color:var(--text-muted)">Prompt: "${esc(p.prompt)}"</div>
      </div>
    `).join("");

    grid.querySelectorAll("[data-proto-id]").forEach((el) => {
      el.addEventListener("click", () => {
        state.activeProtoId = el.dataset.protoId;
        renderPrototypeCards();
        renderPrototypeInspector();
      });
    });
  }

  function renderPrototypeInspector() {
    const p = state.prototypes.find((x) => x.id === state.activeProtoId);
    if (!p) return;
    $("protoActiveBadge").textContent = p.badge;
    $("protoActiveTitle").textContent = p.title;
    $("protoActiveSummary").textContent = p.summary;

    const flow = $("protoPipelineFlow");
    flow.innerHTML = p.pipeline.map((st, idx) => `
      <div class="pipe-node done" data-proto-stage="${idx}">
        <div class="pipe-node-top"><span class="pipe-stage-label">Stage ${idx + 1}</span><span class="pipe-status-pill">Ready</span></div>
        <h4>${esc(st.stage)}</h4>
        <p>${esc(st.detail)}</p>
      </div>
      ${idx < p.pipeline.length - 1 ? `<div class="pipe-connector done" data-proto-conn="${idx}"><svg viewBox="0 0 28 14"><line x1="0" y1="7" x2="28" y2="7"></line></svg></div>` : ""}
    `).join("");

    $("protoSampleRows").innerHTML = p.sample_rows.map((r) => `
      <div class="preview-row">
        <div>
          <h4>${esc(r.name)}</h4>
          <p>${esc(r.role)} · ${esc(r.org)}</p>
          <div class="preview-source">${esc(r.source)}</div>
        </div>
        <div style="text-align:right">
          ${r.email ? `<div class="email-chip">${esc(r.email)}</div>` : ""}
          <div style="margin-top:4px"><span class="badge ${r.email ? "badge-emerald" : "badge-neutral"}">${esc(r.status)}</span></div>
        </div>
      </div>
    `).join("");

    $("protoPayloadCode").textContent = JSON.stringify({ mode: p.mode, prompt: p.prompt, ...p.preset }, null, 2);
  }

  async function simulatePrototype() {
    const nodes = Array.from(document.querySelectorAll("#protoPipelineFlow .pipe-node"));
    const conns = Array.from(document.querySelectorAll("#protoPipelineFlow .pipe-connector"));
    nodes.forEach((n) => {
      n.classList.remove("done", "running");
      n.querySelector(".pipe-status-pill").textContent = "Queued";
    });
    conns.forEach((c) => c.classList.remove("done", "active"));
    for (let i = 0; i < nodes.length; i++) {
      nodes[i].classList.add("running");
      nodes[i].querySelector(".pipe-status-pill").textContent = "Running";
      if (i > 0 && conns[i - 1]) conns[i - 1].classList.add("active");
      await new Promise((r) => setTimeout(r, 420));
      nodes[i].classList.remove("running");
      nodes[i].classList.add("done");
      nodes[i].querySelector(".pipe-status-pill").textContent = "Done";
      if (i > 0 && conns[i - 1]) {
        conns[i - 1].classList.remove("active");
        conns[i - 1].classList.add("done");
      }
    }
  }

  function launchActivePrototypeInWorkspace() {
    const p = state.prototypes.find((x) => x.id === state.activeProtoId);
    if (!p) return;
    setMode(p.mode);
    $("promptInput").value = p.prompt;
    if (p.mode === "academic") {
      $("fieldInput").value = p.preset.research_field || "";
      $("countrySelect").value = p.preset.country || "All (US + EU)";
      $("institutionInput").value = p.preset.institution || "";
    } else {
      $("bizIndustrySelect").value = p.preset.industry || "Startups";
      $("bizSubcategoryInput").value = p.preset.subcategory || "";
      $("bizCountryInput").value = p.preset.country || "";
      $("bizStateInput").value = p.preset.state || "";
      $("bizCityInput").value = p.preset.city || "";
      $("bizCompanyInput").value = p.preset.company_name || "";
      $("bizTitleInput").value = p.preset.job_title || "";
      $("bizLimitInput").value = p.preset.limit || 50;
    }
    navigate("/workspace");
  }

  // ---------------- AUTHENTICATION ----------------
  function updateAuthUI() {
    const loggedIn = Boolean(state.user);
    $("authNavBtn").classList.toggle("hidden", loggedIn);
    $("signOutNavBtn").classList.toggle("hidden", !loggedIn);
    if (loggedIn) {
      $("navUserBadge").classList.remove("hidden");
      $("navUserBadge").textContent = state.user.full_name || state.user.email;
    } else {
      $("navUserBadge").classList.add("hidden");
    }

    const chip = $("navLockChip");
    if (chip) {
      if (!state.authRequired) {
        chip.textContent = "Local";
        chip.className = "lock-chip unlocked";
      } else if (loggedIn) {
        chip.textContent = "Unlocked";
        chip.className = "lock-chip unlocked";
      } else {
        chip.textContent = "Login Required";
        chip.className = "lock-chip";
      }
    }
  }

  function renderWorkspaceGate() {
    const blocked = state.authRequired && !state.user;
    $("workspaceAuthGate").classList.toggle("hidden", !blocked);
    $("workspaceStudio").classList.toggle("hidden", blocked);
    if (!blocked) {
      refreshSavedLeads();
      refreshHistory();
    }
  }

  function setAuthPageMode(mode) {
    state.authMode = mode;
    $("authPageLoginTab").classList.toggle("active", mode === "login");
    $("authPageRegisterTab").classList.toggle("active", mode === "register");
    $("authPageNameWrap").classList.toggle("hidden", mode === "login");
    $("authPageTitle").textContent = mode === "login" ? "Sign in to ScholarScout" : "Create your ScholarScout account";
    $("authPageSubmitBtn").textContent = mode === "login" ? "Sign in & Open Workspace" : "Create Account & Open Workspace";
    $("authPageErr").classList.add("hidden");
  }

  function openAuthModal(mode = "login") {
    state.authMode = mode;
    $("authModal").classList.remove("hidden");
    $("authTabLogin").classList.toggle("active", mode === "login");
    $("authTabRegister").classList.toggle("active", mode === "register");
    $("authNameWrap").classList.toggle("hidden", mode === "login");
    $("authModalTitle").textContent = mode === "login" ? "Sign in" : "Create account";
    $("authErrMsg").classList.add("hidden");
  }

  async function submitAuthCredentials(email, password, fullName, errEl) {
    errEl.classList.add("hidden");
    const endpoint = state.authMode === "login" ? "/api/auth/login" : "/api/auth/register";
    const body = state.authMode === "login" ? { email, password } : { email, password, full_name: fullName };
    const res = await fetch(endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await res.json();
    if (!res.ok) {
      errEl.textContent = data.detail || "Authentication failed";
      errEl.classList.remove("hidden");
      return false;
    }
    state.token = data.access_token;
    state.user = data.user;
    localStorage.setItem("scholarscout_token", state.token);
    updateAuthUI();
    return true;
  }

  function signOut() {
    state.token = "";
    state.user = null;
    localStorage.removeItem("scholarscout_token");
    updateAuthUI();
    if (state.route === "/workspace") renderWorkspaceGate();
  }

  // ---------------- PIPELINE TELEMETRY UI ----------------
  function resetPipelineUI() {
    const stages = ["plan", "fanout", "crawl", "verify"];
    stages.forEach((id) => {
      const node = document.querySelector(`#wsPipelineFlow [data-stage-id="${id}"]`);
      const pill = document.querySelector(`[data-stage-pill="${id}"]`);
      if (node) node.classList.remove("running", "done");
      if (pill) pill.textContent = "Queued";
    });
    document.querySelectorAll("#wsPipelineFlow .pipe-connector").forEach((c) => c.classList.remove("active", "done"));
    state.sourceStats = {};
    state.sourceFilter = "";
    $("clearSourceFilterBtn").classList.add("hidden");
    renderSourceMatrix();
  }

  function updatePipelineStage(id, status, detail, elapsedMs) {
    const node = document.querySelector(`#wsPipelineFlow [data-stage-id="${id}"]`);
    const pill = document.querySelector(`[data-stage-pill="${id}"]`);
    const det = document.querySelector(`[data-stage-detail="${id}"]`);
    if (node) {
      node.classList.remove("running", "done");
      node.classList.add(status === "done" ? "done" : "running");
    }
    if (pill) pill.textContent = status === "done" ? (elapsedMs ? `${(elapsedMs / 1000).toFixed(1)}s` : "Done") : "Running";
    if (det && detail) det.textContent = detail;

    const order = ["plan", "fanout", "crawl", "verify"];
    const idx = order.indexOf(id);
    if (idx > 0) {
      const conn = document.querySelector(`#wsPipelineFlow [data-conn="${idx - 1}"]`);
      if (conn) {
        conn.classList.remove("active", "done");
        conn.classList.add(status === "done" ? "done" : "active");
      }
    }
  }

  function renderSourceMatrix() {
    const defs = state.mode === "academic" ? ACAD_SOURCES : BIZ_SOURCES;
    $("sourceMatrix").innerHTML = defs.map((s) => {
      const st = state.sourceStats[s.id] || { status: "idle", count: 0 };
      const cls = [
        "source-tile",
        st.status === "running" ? "running" : (st.status === "done" ? "done" : ""),
        state.sourceFilter === s.id ? "active-filter" : "",
      ].filter(Boolean).join(" ");
      const countText = st.status === "running" ? "..." : String(st.count ?? 0);
      return `
        <button type="button" class="${cls}" data-source-filter="${esc(s.id)}">
          <span class="source-tile-name">${esc(s.label)}</span>
          <span class="source-tile-count">${esc(countText)}</span>
        </button>
      `;
    }).join("");

    $("sourceMatrix").querySelectorAll("[data-source-filter]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const sid = btn.dataset.sourceFilter;
        state.sourceFilter = state.sourceFilter === sid ? "" : sid;
        $("clearSourceFilterBtn").classList.toggle("hidden", !state.sourceFilter);
        renderSourceMatrix();
        renderResults();
      });
    });
  }

  function appendLog(msg) {
    const box = $("logBox");
    const row = document.createElement("div");
    const ts = new Date().toLocaleTimeString([], { hour12: false });
    row.textContent = `[${ts}] ${msg}`;
    box.appendChild(row);
    box.scrollTop = box.scrollHeight;
  }

  // ---------------- MODE & SUBTABS ----------------
  function setMode(mode) {
    state.mode = mode;
    $("modeAcademicBtn").classList.toggle("active", mode === "academic");
    $("modeBusinessBtn").classList.toggle("active", mode === "business");
    $("academicFilters").classList.toggle("hidden", mode !== "academic");
    $("businessFilters").classList.toggle("hidden", mode !== "business");
    renderSourceMatrix();
    renderTableHeader();
    renderResults();
  }

  function setSubtab(tab) {
    state.subtab = tab;
    $("subtabDiscoverBtn").classList.toggle("active", tab === "discover");
    $("subtabSavedBtn").classList.toggle("active", tab === "saved");
    $("subtabHistoryBtn").classList.toggle("active", tab === "history");
    $("discoverView").classList.toggle("hidden", tab !== "discover");
    $("savedView").classList.toggle("hidden", tab !== "saved");
    $("historyView").classList.toggle("hidden", tab !== "history");
    if (tab === "saved") refreshSavedLeads();
    if (tab === "history") refreshHistory();
  }

  function buildAcademicPayload() {
    const roles = Array.from(document.querySelectorAll(".role-check:checked")).map((el) => el.value);
    return {
      research_field: $("fieldInput").value.trim(),
      country: $("countrySelect").value,
      institution: $("institutionInput").value.trim(),
      roles: roles.length ? roles : ["PhD Student", "PhD Graduate in Academia", "Research Scholar"],
      only_with_email: $("onlyEmailCheck").checked,
      max_results: 200,
    };
  }

  function buildBusinessPayload() {
    return {
      industry: $("bizIndustrySelect").value,
      subcategory: $("bizSubcategoryInput").value.trim(),
      country: $("bizCountryInput").value.trim(),
      state: $("bizStateInput").value.trim(),
      city: $("bizCityInput").value.trim(),
      company_name: $("bizCompanyInput").value.trim(),
      company_size: $("bizSizeSelect").value,
      job_title: $("bizTitleInput").value.trim(),
      keywords: $("bizKeywordsInput").value.trim(),
      limit: Math.max(5, Math.min(200, Number($("bizLimitInput").value) || 50)),
      only_with_email: $("bizOnlyEmailCheck").checked,
    };
  }

  function applyPlannedQuery(data) {
    setMode(data.mode);
    const q = data.query || {};
    if (data.mode === "academic") {
      $("fieldInput").value = q.research_field || "";
      $("countrySelect").value = q.country || "All (US + EU)";
      $("institutionInput").value = q.institution || "";
    } else {
      $("bizIndustrySelect").value = q.industry || "Startups";
      $("bizSubcategoryInput").value = q.subcategory || "";
      $("bizCountryInput").value = q.country || "";
      $("bizStateInput").value = q.state || "";
      $("bizCityInput").value = q.city || "";
      $("bizCompanyInput").value = q.company_name || "";
      $("bizTitleInput").value = q.job_title || "";
      $("bizKeywordsInput").value = q.keywords || "";
      if (q.limit) $("bizLimitInput").value = q.limit;
    }

    $("agentPlanBox").classList.remove("hidden");
    $("agentPlanModeBadge").textContent = data.mode === "business" ? "Business B2B" : "Academic Research";
    const entries = Object.entries(q).filter(([, v]) => v && (!Array.isArray(v) || v.length));
    $("agentPlanChips").innerHTML = entries.slice(0, 6).map(([k, v]) =>
      `<span class="plan-chip">${esc(k)}: ${esc(Array.isArray(v) ? v.join(", ") : v)}</span>`
    ).join("");
    $("agentPlanSteps").innerHTML = (data.steps || []).map((st, idx) => `
      <div style="background:var(--surface); border:1px solid var(--border); border-radius:8px; padding:8px 10px">
        <strong style="display:block; color:var(--text)">${idx + 1}. ${esc(st.title)}</strong>
        <span style="color:var(--text-secondary)">${esc(st.detail)}</span>
      </div>
    `).join("");
  }

  async function planAgent(andRun = false) {
    const prompt = $("promptInput").value.trim();
    if (!prompt) {
      $("statusMsg").textContent = "Type a natural-language prompt first.";
      return;
    }
    $("planAgentBtn").disabled = true;
    try {
      const res = await apiFetch("/api/agent/plan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ prompt, preferred_mode: "auto", max_results: 120 }),
      });
      if (!res.ok) {
        if (res.status === 401) openAuthModal("login");
        return;
      }
      const data = await res.json();
      state.plannedPayload = data;
      applyPlannedQuery(data);
      if (andRun) {
        await runLiveSearch(data.mode);
      }
    } finally {
      $("planAgentBtn").disabled = false;
    }
  }

  async function runLiveSearch(overrideMode = null) {
    const mode = overrideMode || state.mode;
    if (overrideMode && overrideMode !== state.mode) setMode(overrideMode);
    const payload = mode === "academic" ? buildAcademicPayload() : buildBusinessPayload();

    state.results = [];
    state.selectedIndices.clear();
    $("logBox").innerHTML = "";
    resetPipelineUI();
    renderResults();

    $("searchBtn").disabled = true;
    $("bizSearchBtn").disabled = true;
    $("askBtn").disabled = true;
    $("statusMsg").textContent = `Running ${mode} pipeline...`;

    const endpoint = mode === "academic" ? "/api/search/stream" : "/api/business/search/stream";
    try {
      const res = await apiFetch(endpoint, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (!res.ok) {
        const errText = res.status === 401 ? "Please sign in to run searches." : `Error HTTP ${res.status}`;
        $("statusMsg").textContent = errText;
        if (res.status === 401) openAuthModal("login");
        return;
      }

      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buf = "";
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        const frames = buf.split("\n\n");
        buf = frames.pop() || "";
        for (const frame of frames) {
          const line = frame.split("\n").find((l) => l.startsWith("data: "));
          if (!line) continue;
          const evt = JSON.parse(line.slice(6));
          if (evt.type === "stage") {
            updatePipelineStage(evt.id, evt.status, evt.detail, evt.elapsed_ms);
          } else if (evt.type === "source") {
            const prev = state.sourceStats[evt.id] || { status: "idle", count: 0 };
            state.sourceStats[evt.id] = {
              status: evt.status,
              count: evt.id === "web_search" ? Math.max(prev.count || 0, evt.count || 0) : (evt.count || 0),
            };
            renderSourceMatrix();
          } else if (evt.type === "log") {
            $("statusMsg").textContent = evt.message;
            appendLog(evt.message);
          } else if (evt.type === "result") {
            state.results = evt.results || [];
            renderResults();
            $("statusMsg").textContent = `Completed: ${evt.count} contacts (${evt.with_email_count} with public emails).`;
            refreshHistory();
          } else if (evt.type === "error") {
            $("statusMsg").textContent = `Error: ${evt.message}`;
            appendLog(`ERROR: ${evt.message}`);
          }
        }
      }
    } catch (err) {
      $("statusMsg").textContent = `Connection interrupted: ${err.message}`;
    } finally {
      $("searchBtn").disabled = false;
      $("bizSearchBtn").disabled = false;
      $("askBtn").disabled = false;
    }
  }

  // ---------------- ANALYTICS & RESULTS TABLE ----------------
  function renderAnalytics(rows) {
    const emailField = state.mode === "academic" ? "email" : "business_email";
    const orgField = state.mode === "academic" ? "institution" : "company_name";
    let verPub = 0, mxOnly = 0, blank = 0;
    const orgMap = {};

    rows.forEach((r) => {
      const em = r[emailField] || "";
      if (!em) blank++;
      else if (r.email_status === "verified_public_and_mx") verPub++;
      else mxOnly++;
      const org = (r[orgField] || "").trim();
      if (org) orgMap[org] = (orgMap[org] || 0) + 1;
    });

    const total = rows.length || 1;
    const withEmail = verPub + mxOnly;
    $("countBadge").textContent = String(rows.length);
    $("emailBadge").textContent = String(withEmail);
    $("mxRateBadge").textContent = rows.length ? `${Math.round((withEmail / rows.length) * 100)}%` : "0%";

    $("cntVerified").textContent = String(verPub);
    $("cntMx").textContent = String(mxOnly);
    $("cntBlank").textContent = String(blank);
    $("segVerified").style.width = `${(verPub / total) * 100}%`;
    $("segMx").style.width = `${(mxOnly / total) * 100}%`;
    $("segBlank").style.width = `${(blank / total) * 100}%`;

    const topOrgs = Object.entries(orgMap).sort((a, b) => b[1] - a[1]).slice(0, 4);
    const maxCnt = topOrgs[0]?.[1] || 1;
    $("orgBars").innerHTML = topOrgs.length ? topOrgs.map(([name, cnt]) => `
      <div class="org-bar-row">
        <span class="org-bar-name" title="${esc(name)}">${esc(name)}</span>
        <div class="org-bar-track"><div class="org-bar-fill" style="width:${Math.round((cnt / maxCnt) * 100)}%"></div></div>
        <span class="mono" style="text-align:right; color:var(--text-muted)">${cnt}</span>
      </div>
    `).join("") : '<div style="font-size:12.5px; color:var(--text-muted)">Run a search to visualize organization distribution.</div>';
  }

  function renderTableHeader() {
    if (state.mode === "academic") {
      $("resultsHead").innerHTML = `<tr><th style="width:36px"><input type="checkbox" id="selectAllRows" /></th><th>Name</th><th>Current Role</th><th>Institution</th><th>Research Area</th><th>Academic Email</th><th>Source Page</th></tr>`;
    } else {
      $("resultsHead").innerHTML = `<tr><th style="width:36px"><input type="checkbox" id="selectAllRows" /></th><th>Full Name</th><th>Designation</th><th>Company</th><th>Business Email</th><th>Location &amp; Links</th><th>Confidence</th></tr>`;
    }
    $("selectAllRows")?.addEventListener("change", (e) => {
      const filtered = getFilteredResults();
      state.selectedIndices.clear();
      if (e.target.checked) filtered.forEach(({ idx }) => state.selectedIndices.add(idx));
      renderResults();
    });
  }

  function getFilteredResults() {
    const q = ($("tableFilterInput").value || "").trim().toLowerCase();
    const emailField = state.mode === "academic" ? "email" : "business_email";
    return state.results
      .map((r, idx) => ({ r, idx }))
      .filter(({ r }) => {
        if (state.sourceFilter) {
          const st = (r.source_type || "").toLowerCase();
          if (state.sourceFilter === "web_search" && !st.includes("university") && !st.includes("web")) return false;
          else if (state.sourceFilter === "optional_paid" && !st.includes("company")) return false;
          else if (!["web_search", "optional_paid"].includes(state.sourceFilter) && !st.includes(state.sourceFilter.split("_")[0])) return false;
        }
        if (state.quickFilter === "email" && !r[emailField]) return false;
        if (state.quickFilter === "verified" && !r.email_mx_valid && r.confidence !== "High") return false;
        if (!q) return true;
        return JSON.stringify(r).toLowerCase().includes(q);
      });
  }

  function updateExportButtons() {
    const hasRows = state.results.length > 0;
    const emailField = state.mode === "academic" ? "email" : "business_email";
    const hasEmails = state.results.some((r) => r[emailField]);
    $("exportCsvBtn").disabled = !hasRows;
    $("exportExcelBtn").disabled = !hasRows;
    $("exportJsonBtn").disabled = !hasRows;
    $("copyAllEmailsBtn").disabled = !hasEmails;
    $("saveSelectedBtn").disabled = !hasRows;
    $("selectedBadge").textContent = String(state.selectedIndices.size);
  }

  function renderResults() {
    const tbody = $("resultsBody");
    const rows = getFilteredResults();
    renderAnalytics(state.results);
    updateExportButtons();

    if (!rows.length) {
      tbody.innerHTML = '<tr><td colspan="7" style="text-align:center; padding:40px; color:var(--text-muted)">No matching contacts loaded yet.</td></tr>';
      return;
    }

    tbody.innerHTML = rows.map(({ r, idx }) => {
      const chk = state.selectedIndices.has(idx) ? "checked" : "";
      if (state.mode === "academic") {
        const emHtml = r.email
          ? `<span class="email-chip">${esc(r.email)}</span><button type="button" class="copy-btn" data-copy="${esc(r.email)}">Copy</button><div style="margin-top:4px"><span class="badge ${r.email_mx_valid ? "badge-emerald" : "badge-amber"}">${r.email_mx_valid ? "Valid · MX OK" : "Unverified"}</span></div>`
          : `<span style="color:var(--text-muted); font-size:12px">Blank (unlisted)</span>`;
        return `
          <tr>
            <td><input type="checkbox" class="row-check" data-idx="${idx}" ${chk} /></td>
            <td><strong>${esc(r.name)}</strong></td>
            <td><div>${esc(r.current_role)}</div><span class="badge badge-neutral" style="margin-top:4px">${esc(r.role_category)}</span></td>
            <td><div>${esc(r.institution)}</div><div style="font-size:12px; color:var(--text-muted)">${esc(r.country)}</div></td>
            <td style="max-width:230px; color:var(--text-secondary)">${esc(r.research_area || "—")}</td>
            <td>${emHtml}</td>
            <td><a href="${esc(r.source_url)}" target="_blank" rel="noopener" style="text-decoration:underline; text-underline-offset:3px">${esc(cleanHost(r.source_url))}</a><div class="mono" style="font-size:11px; color:var(--text-muted); margin-top:2px">${esc(r.source_type)}</div></td>
          </tr>
        `;
      }
      const bEm = r.business_email
        ? `<span class="email-chip">${esc(r.business_email)}</span><button type="button" class="copy-btn" data-copy="${esc(r.business_email)}">Copy</button><div style="margin-top:4px"><span class="badge badge-emerald">${r.email_mx_valid ? "Valid · MX OK" : "Public"}</span></div>`
        : `<span style="color:var(--text-muted); font-size:12px">Blank (unlisted)</span>`;
      const confCls = r.confidence === "High" ? "badge-emerald" : (r.confidence === "Medium" ? "badge-amber" : "badge-neutral");
      return `
        <tr>
          <td><input type="checkbox" class="row-check" data-idx="${idx}" ${chk} /></td>
          <td><strong>${esc(r.full_name)}</strong></td>
          <td>${esc(r.designation || "—")}</td>
          <td><div><strong>${esc(r.company_name || "—")}</strong></div><div style="font-size:12px; color:var(--text-muted)">${esc(r.business_category || "")}</div></td>
          <td>${bEm}</td>
          <td><div>${esc(r.location || "—")}</div><div style="display:flex; gap:8px; font-size:11.5px; margin-top:4px">${r.company_website ? `<a href="${esc(r.company_website)}" target="_blank" rel="noopener" style="text-decoration:underline">Site</a>` : ""}${r.source_url ? `<a href="${esc(r.source_url)}" target="_blank" rel="noopener" style="text-decoration:underline">Source</a>` : ""}</div></td>
          <td><span class="badge ${confCls}">${esc(r.confidence || "Low")} (${Math.round((r.confidence_score || 0) * 100)}%)</span></td>
        </tr>
      `;
    }).join("");

    tbody.querySelectorAll(".row-check").forEach((el) => {
      el.addEventListener("change", () => {
        const i = Number(el.dataset.idx);
        if (el.checked) state.selectedIndices.add(i);
        else state.selectedIndices.delete(i);
        updateExportButtons();
      });
    });

    tbody.querySelectorAll("[data-copy]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        await navigator.clipboard.writeText(btn.dataset.copy);
        btn.textContent = "Copied";
        setTimeout(() => { btn.textContent = "Copy"; }, 1100);
      });
    });
  }

  // ---------------- SAVED LEADS, JOBS & EXPORTS ----------------
  async function refreshSavedLeads() {
    if (state.authRequired && !state.user) return;
    const res = await apiFetch("/api/leads");
    if (!res.ok) return;
    const data = await res.json();
    state.savedLeads = data.leads || [];
    $("savedCountNum").textContent = String(state.savedLeads.length);
    $("savedLeadsBody").innerHTML = state.savedLeads.length ? state.savedLeads.map((l) => `
      <tr>
        <td><strong>${esc(l.name)}</strong></td>
        <td>${esc(l.designation || "—")}</td>
        <td>${esc(l.organization || "—")}</td>
        <td>${l.email ? `<span class="email-chip">${esc(l.email)}</span>` : "—"}</td>
        <td><span class="badge badge-neutral">${esc(l.confidence || l.mode)}</span></td>
        <td>${l.source_url ? `<a href="${esc(l.source_url)}" target="_blank" rel="noopener" style="text-decoration:underline">${esc(cleanHost(l.source_url))}</a>` : "—"}</td>
        <td><button type="button" class="btn btn-secondary btn-sm" data-del-lead="${l.id}">Delete</button></td>
      </tr>
    `).join("") : '<tr><td colspan="7" style="text-align:center; padding:34px; color:var(--text-muted)">No saved leads yet.</td></tr>';

    $("savedLeadsBody").querySelectorAll("[data-del-lead]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        await apiFetch(`/api/leads/${btn.dataset.delLead}`, { method: "DELETE" });
        refreshSavedLeads();
      });
    });
  }

  async function saveSelectedLeads() {
    const indices = state.selectedIndices.size ? Array.from(state.selectedIndices) : state.results.map((_, i) => i);
    const leads = indices.map((i) => {
      const r = state.results[i];
      if (!r) return null;
      return state.mode === "academic"
        ? { mode: "academic", name: r.name, designation: r.current_role, organization: r.institution, category: r.research_area, email: r.email || "", email_status: r.email_status || "", website: r.source_url || "", location: r.country || "", source_url: r.source_url || "", confidence: r.email_mx_valid ? "High" : "Medium", confidence_score: r.email_mx_valid ? 0.9 : 0.55, raw_json: r }
        : { mode: "business", name: r.full_name, designation: r.designation || "", organization: r.company_name || "", category: r.business_category || "", email: r.business_email || "", email_status: r.email_status || "", profile_url: r.profile_url || "", website: r.company_website || "", location: r.location || "", source_url: r.source_url || "", confidence: r.confidence || "Medium", confidence_score: r.confidence_score || 0.5, raw_json: r };
    }).filter(Boolean);
    if (!leads.length) return;
    const res = await apiFetch("/api/leads/bulk", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ leads }) });
    if (res.ok) {
      const data = await res.json();
      $("statusMsg").textContent = `Saved ${data.saved_count} new contact(s) to your account.`;
      refreshSavedLeads();
    }
  }

  async function queueBackgroundJob() {
    const body = state.mode === "academic"
      ? { mode: "academic", academic_query: buildAcademicPayload() }
      : { mode: "business", business_query: buildBusinessPayload() };
    const res = await apiFetch("/api/jobs", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    if (!res.ok) {
      if (res.status === 401) openAuthModal("login");
      return;
    }
    const job = await res.json();
    $("statusMsg").textContent = `Background job ${job.id} queued.`;
    setSubtab("history");
  }

  async function refreshHistory() {
    if (state.authRequired && !state.user) return;
    const res = await apiFetch("/api/history");
    if (!res.ok) return;
    const data = await res.json();
    state.jobs = data.items || [];
    const hasRunning = state.jobs.some((j) => j.status === "queued" || j.status === "running");
    if (hasRunning && !state.pollTimer) state.pollTimer = setInterval(refreshHistory, 3000);
    else if (!hasRunning && state.pollTimer) { clearInterval(state.pollTimer); state.pollTimer = null; }

    $("jobsBody").innerHTML = state.jobs.length ? state.jobs.map((j) => {
      const cls = j.status === "completed" ? "badge-emerald" : (j.status === "failed" ? "badge-amber" : "badge-blue");
      return `
        <tr>
          <td class="mono">${esc(j.id)}</td>
          <td><span class="badge badge-neutral">${esc(j.mode)}</span></td>
          <td><div><strong>${esc(j.summary)}</strong></div><div style="font-size:12px; color:var(--text-muted)">${esc(j.progress_message)}</div></td>
          <td><span class="badge ${cls}">${esc(j.status)}</span></td>
          <td>${j.total_found} (${j.with_email_count} emails)</td>
          <td>${j.status === "completed" ? `<button type="button" class="btn btn-secondary btn-sm" data-load-job="${esc(j.id)}">Load</button>` : "—"}</td>
        </tr>
      `;
    }).join("") : '<tr><td colspan="6" style="text-align:center; padding:34px; color:var(--text-muted)">No jobs recorded yet.</td></tr>';

    $("jobsBody").querySelectorAll("[data-load-job]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const resJ = await apiFetch(`/api/jobs/${btn.dataset.loadJob}`);
        if (!resJ.ok) return;
        const job = await resJ.json();
        setMode(job.mode);
        state.results = job.results || [];
        setSubtab("discover");
        renderResults();
        $("statusMsg").textContent = `Loaded ${state.results.length} contacts from job ${job.id}.`;
      });
    });
  }

  async function downloadExport(kind) {
    if (!state.results.length) return;
    if (kind === "json") {
      const blob = new Blob([JSON.stringify(state.results, null, 2)], { type: "application/json" });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = `${state.mode}_contacts.json`;
      a.click();
      return;
    }
    const url = kind === "excel" ? "/api/export/excel" : "/api/export/csv/universal";
    const res = await apiFetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ mode: state.mode, results: state.results }),
    });
    if (!res.ok) return;
    const blob = await res.blob();
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `${state.mode}_contacts.${kind === "excel" ? "xlsx" : "csv"}`;
    a.click();
  }

  // ---------------- INIT ----------------
  async function init() {
    renderHeroPreview(false);
    renderSourceMatrix();

    $("heroAcadTab").addEventListener("click", () => { state.heroMode = "academic"; renderHeroPreview(true); });
    $("heroBizTab").addEventListener("click", () => { state.heroMode = "business"; renderHeroPreview(true); });
    $("heroRunSimBtn").addEventListener("click", runHeroSimulation);
    $("protoSimulateBtn")?.addEventListener("click", simulatePrototype);
    $("protoLaunchWorkspaceBtn")?.addEventListener("click", launchActivePrototypeInWorkspace);

    document.querySelectorAll("#faqList .faq-q").forEach((btn) => {
      btn.addEventListener("click", () => btn.closest(".faq-item").classList.toggle("open"));
    });

    $("modeAcademicBtn").addEventListener("click", () => setMode("academic"));
    $("modeBusinessBtn").addEventListener("click", () => setMode("business"));
    $("subtabDiscoverBtn").addEventListener("click", () => setSubtab("discover"));
    $("subtabSavedBtn").addEventListener("click", () => setSubtab("saved"));
    $("subtabHistoryBtn").addEventListener("click", () => setSubtab("history"));

    $("planAgentBtn").addEventListener("click", () => planAgent(false));
    $("askBtn").addEventListener("click", () => planAgent(true));
    $("runPlannedBtn").addEventListener("click", () => runLiveSearch(state.plannedPayload?.mode || state.mode));
    $("searchBtn").addEventListener("click", () => runLiveSearch("academic"));
    $("bizSearchBtn").addEventListener("click", () => runLiveSearch("business"));
    $("queueJobBtn").addEventListener("click", queueBackgroundJob);
    $("bizQueueJobBtn").addEventListener("click", queueBackgroundJob);
    $("toggleLogsBtn").addEventListener("click", () => $("logBox").classList.toggle("hidden"));
    $("clearSourceFilterBtn").addEventListener("click", () => {
      state.sourceFilter = "";
      $("clearSourceFilterBtn").classList.add("hidden");
      renderSourceMatrix();
      renderResults();
    });

    $("tableFilterInput").addEventListener("input", renderResults);
    document.querySelectorAll("[data-qf]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.quickFilter = btn.dataset.qf;
        document.querySelectorAll("[data-qf]").forEach((b) => b.classList.toggle("active", b === btn));
        renderResults();
      });
    });

    document.querySelectorAll("[data-acad-preset]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const p = {
          ml: { f: "machine learning", c: "All (US + EU)", i: "" },
          mit: { f: "mechanistic interpretability", c: "United States", i: "MIT" },
          tum: { f: "computer vision", c: "Germany", i: "TU Munich" },
          inria: { f: "reinforcement learning", c: "France", i: "INRIA" },
        }[btn.dataset.acadPreset];
        if (!p) return;
        $("fieldInput").value = p.f;
        $("countrySelect").value = p.c;
        $("institutionInput").value = p.i;
      });
    });

    document.querySelectorAll("[data-biz-preset]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const p = {
          ca_ai: { ind: "Startups", sub: "AI", c: "United States", st: "California", t: "Founder", co: "" },
          eu_saas: { ind: "SaaS and Technology", sub: "SaaS", c: "Germany", st: "", t: "CTO", co: "" },
          stripe: { ind: "SaaS and Technology", sub: "", c: "", st: "", t: "CEO, CTO, Founder", co: "stripe.com" },
        }[btn.dataset.bizPreset];
        if (!p) return;
        $("bizIndustrySelect").value = p.ind;
        $("bizSubcategoryInput").value = p.sub;
        $("bizCountryInput").value = p.c;
        $("bizStateInput").value = p.st;
        $("bizTitleInput").value = p.t;
        $("bizCompanyInput").value = p.co;
      });
    });

    $("verifyEmailBtn").addEventListener("click", async () => {
      const em = $("verifyEmailInput").value.trim();
      if (!em) return;
      $("verifyResult").textContent = "Verifying...";
      const res = await apiFetch("/api/verify-email", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: em, check_smtp: true }),
      });
      if (!res.ok) {
        $("verifyResult").textContent = res.status === 401 ? "Sign in required to verify emails." : "Verification failed.";
        return;
      }
      const d = await res.json();
      $("verifyResult").style.color = d.mx_valid ? "var(--emerald)" : "var(--red)";
      $("verifyResult").textContent = `${d.mx_valid ? "[VERIFIED]" : "[INVALID]"} ${d.detail}`;
    });

    $("saveSelectedBtn").addEventListener("click", saveSelectedLeads);
    $("copyAllEmailsBtn").addEventListener("click", async () => {
      const field = state.mode === "academic" ? "email" : "business_email";
      const list = Array.from(new Set(state.results.map((r) => r[field]).filter(Boolean)));
      await navigator.clipboard.writeText(list.join("\n"));
      $("statusMsg").textContent = `Copied ${list.length} email(s) to clipboard.`;
    });
    $("exportCsvBtn").addEventListener("click", () => downloadExport("csv"));
    $("exportExcelBtn").addEventListener("click", () => downloadExport("excel"));
    $("exportJsonBtn").addEventListener("click", () => downloadExport("json"));
    $("refreshSavedBtn").addEventListener("click", refreshSavedLeads);
    $("refreshHistoryBtn").addEventListener("click", refreshHistory);
    $("exportSavedExcelBtn").addEventListener("click", async () => {
      if (!state.savedLeads.length) return;
      const mapped = state.savedLeads.map((l) => ({ full_name: l.name, designation: l.designation, company_name: l.organization, business_category: l.category, business_email: l.email, email_status: l.email_status, profile_url: l.profile_url, company_website: l.website, location: l.location, source_url: l.source_url, confidence: l.confidence, confidence_score: l.confidence_score }));
      const res = await apiFetch("/api/export/excel", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ mode: "business", results: mapped }) });
      if (!res.ok) return;
      const blob = await res.blob();
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = "saved_leads.xlsx";
      a.click();
    });

    // Auth listeners
    $("signOutNavBtn").addEventListener("click", signOut);
    $("closeAuthModal").addEventListener("click", () => $("authModal").classList.add("hidden"));
    $("authTabLogin").addEventListener("click", () => openAuthModal("login"));
    $("authTabRegister").addEventListener("click", () => openAuthModal("register"));
    $("authPageLoginTab").addEventListener("click", () => setAuthPageMode("login"));
    $("authPageRegisterTab").addEventListener("click", () => setAuthPageMode("register"));

    $("authForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const ok = await submitAuthCredentials($("authEmailInput").value.trim(), $("authPassInput").value, $("authNameInput").value.trim(), $("authErrMsg"));
      if (ok) {
        $("authModal").classList.add("hidden");
        renderWorkspaceGate();
      }
    });

    $("authPageForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const ok = await submitAuthCredentials($("authPageEmail").value.trim(), $("authPagePass").value, $("authPageName").value.trim(), $("authPageErr"));
      if (ok) {
        const params = new URLSearchParams(window.location.search);
        navigate(params.get("next") || "/workspace");
      }
    });

    // Bootstrap server capabilities & active session
    try {
      const cap = await (await fetch("/api/config/capabilities")).json();
      state.authRequired = Boolean(cap.auth_required);
    } catch {}
    try {
      const cRes = await (await fetch("/api/countries")).json();
      const sel = $("countrySelect");
      (cRes.eu_countries || []).forEach((name) => {
        const opt = document.createElement("option");
        opt.value = name;
        opt.textContent = name;
        sel.appendChild(opt);
      });
    } catch {}
    if (state.token) {
      const meRes = await apiFetch("/api/auth/me");
      if (meRes.ok) state.user = await meRes.json();
      else { state.token = ""; localStorage.removeItem("scholarscout_token"); }
    }
    updateAuthUI();
    navigate(window.location.pathname + window.location.search, false);
  }

  init();
})();
