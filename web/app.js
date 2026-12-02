"use strict";
const $ = (id) => document.getElementById(id);
const setText = (id, value) => {
  if ($(id).textContent !== value) $(id).textContent = value;
};
const esc = (value) =>
  String(value ?? "—").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
const icons = {
  refresh: '<path d="M20 11a8 8 0 1 0-2.3 6M20 4v7h-7"/>',
  search: '<circle cx="10" cy="10" r="6"/><path d="m15 15 6 6"/>',
  close: '<path d="m6 6 12 12M6 18 18 6"/>',
  overview:
    '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',
  services: '<path d="m12 3 9 5-9 5-9-5 9-5Zm-9 9 9 5 9-5M3 16l9 5 9-5"/>',
  schedules: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  backups:
    '<path d="M12 3 4 6v6c0 5 8 9 8 9s8-4 8-9V6l-8-3Z"/><path d="m8 12 3 3 5-6"/>',
  storage:
    '<ellipse cx="12" cy="6" rx="8" ry="3"/><path d="M4 6v6c0 4 16 4 16 0V6M4 12v6c0 4 16 4 16 0v-6"/>',
  host: '<rect x="4" y="3" width="16" height="7" rx="2"/><rect x="4" y="14" width="16" height="7" rx="2"/><path d="M8 6h.01M8 17h.01M12 6h5M12 17h5"/>',
  docker:
    '<path d="m12 3 8 4.5v9L12 21l-8-4.5v-9L12 3Z"/><path d="m4 7.5 8 5 8-5M12 12.5V21"/>',
  systemd: '<circle cx="12" cy="12" r="8"/><path d="m10 8 5 4-5 4Z"/>',
};
const icon = (name) =>
  `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${icons[name] || icons.services}</svg>`;
$("refresh-icon").innerHTML = icon("refresh");
$("search-icon").innerHTML = icon("search");
$("close-detail").innerHTML = icon("close");
const views = {
  overview: ["Overview", "Overview", ""],
  services: ["Services", "Services", ""],
  schedules: ["Schedules", "Schedules", ""],
  backups: ["Backups", "Backups", ""],
  storage: ["Storage", "Storage", ""],
};
let current = "overview",
  snapshot = null,
  kind = "all",
  visibleRows = [],
  attentionRows = [],
  fetching = false,
  brandName = "Yagura",
  detailRequest = 0,
  connectionLost = false,
  renderedLastKnown = false,
  detailContext = null;
let askState = null;
const humanBytes = (n) => {
  if (!Number.isFinite(n)) return "—";
  const units = ["B", "KiB", "MiB", "GiB", "TiB", "PiB"];
  let i = 0;
  while (n >= 1024 && i < units.length - 1) {
    n /= 1024;
    i++;
  }
  return `${n.toFixed(n < 10 && i > 0 ? 1 : 0)} ${units[i]}`;
};
const duration = (seconds) => {
  if (seconds == null) return "—";
  const days = Math.floor(seconds / 86400);
  return days
    ? `${days}d ${Math.floor((seconds % 86400) / 3600)}h`
    : `${Math.floor(seconds / 3600)}h ${Math.floor((seconds % 3600) / 60)}m`;
};
const timeValue = (value) => {
  if (!value) return null;
  const d =
    typeof value === "number" ? new Date(value * 1000) : new Date(value);
  return Number.isNaN(d.getTime()) ? null : d;
};
const ago = (value) => {
  const d = timeValue(value);
  if (!d) return "Not reported";
  let s = Math.round((Date.now() - d.getTime()) / 1000);
  const future = s < 0;
  s = Math.abs(s);
  const label =
    s < 60
      ? "just now"
      : s < 3600
        ? `${Math.floor(s / 60)}m`
        : s < 86400
          ? `${Math.floor(s / 3600)}h`
          : `${Math.floor(s / 86400)}d`;
  return label === "just now" ? label : future ? `in ${label}` : `${label} ago`;
};
const date = (value) => {
  const d = timeValue(value);
  return d
    ? d.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })
    : "Not reported";
};
const pill = (state, label) =>
  `<span class="pill ${["running", "completed", "failed", "stopped", "unknown", "stale", "warning"].includes(state) ? state : "unknown"}"><span class="status-dot"></span>${esc(label || { completed: "Completed", running: "Running", failed: "Failed", stopped: "Stopped", unknown: "Unknown", stale: "Stale", warning: "Partial" }[state] || state)}</span>`;
const bar = (n, status = "") =>
  `<div class="bar"><div class="bar-fill ${status}" data-width="${Math.max(0, Math.min(100, Number(n) || 0))}"></div></div>`;
function setBars() {
  document
    .querySelectorAll("[data-width]")
    .forEach((el) => el.style.setProperty("--width", `${el.dataset.width}%`));
}
function selectedHosts() {
  const id = $("host-filter").value;
  return (snapshot?.hosts || []).filter((h) => id === "all" || h.id === id);
}
function snapshotIsOld() {
  return Boolean(
    snapshot?.updatedAt &&
    Date.now() / 1000 - snapshot.updatedAt >
      (snapshot.refreshSeconds || 30) * 3,
  );
}
function usingLastKnown() {
  return connectionLost || snapshotIsOld();
}
function rowsFor(key) {
  return selectedHosts().flatMap((h) =>
    (h[key] || []).map((row) => ({
      ...row,
      host: h.name,
      hostId: h.id,
      hostOnline: h.online && !usingLastKnown(),
    })),
  );
}
function navigation() {
  const counts = snapshot
    ? {
        services: snapshot.hosts.reduce((n, h) => n + h.services.length, 0),
        schedules: snapshot.hosts.reduce((n, h) => n + h.schedules.length, 0),
        backups: snapshot.hosts.reduce((n, h) => n + h.backups.length, 0),
        storage: snapshot.hosts.reduce((n, h) => n + h.disks.length, 0),
      }
    : {};
  $("navigation").innerHTML = Object.entries(views)
    .map(
      ([key, [label]]) =>
        `<button class="nav-button ${current === key ? "active" : ""}" data-view="${key}" ${current === key ? 'aria-current="page"' : ""}><span class="nav-icon">${icon(key)}</span>${label}${counts[key] !== undefined ? `<span class="nav-number">${counts[key]}</span>` : ""}</button>`,
    )
    .join("");
}
function summary() {
  const hosts = snapshot.hosts,
    services = hosts.flatMap((h) => h.services),
    schedules = hosts.flatMap((h) => h.schedules),
    backups = hosts.flatMap((h) => h.backups),
    disks = hosts.flatMap((h) => h.disks),
    online = hosts.filter((h) => h.online).length;
  const failed = services.filter((s) => s.state === "failed").length,
    running = services.filter((s) => s.state === "running").length,
    full = disks.filter((d) => d.percent >= 85).length;
  const cards = [
    [
      "Hosts",
      `${online}<span>/ ${hosts.length}</span>`,
      usingLastKnown()
        ? "Last known"
        : online === hosts.length
          ? "Online"
          : `${hosts.length - online} offline`,
      "host",
      online === hosts.length && !usingLastKnown()
        ? "positive"
        : "warning-text",
      "overview",
    ],
    [
      "Services",
      `${running}<span>/ ${services.length}</span>`,
      `${failed} failed · ${services.filter((s) => s.state === "stopped").length} stopped`,
      "services",
      failed ? "warning-text" : "positive",
      "services",
    ],
    [
      "Schedules",
      `${schedules.length}`,
      `${schedules.filter((s) => s.kind === "timer").length} timers · ${schedules.filter((s) => s.kind === "cron").length} cron`,
      "schedules",
      "",
      "schedules",
    ],
    [
      "Storage",
      `${full}`,
      full ? "≥85%" : "No alerts",
      "storage",
      full ? "warning-text" : "positive",
      "storage",
    ],
  ];
  $("summary").innerHTML = cards
    .map(
      ([title, value, sub, ic, cls, view]) =>
        `<article class="summary-card" tabindex="0" role="button" data-card-view="${view}" aria-label="${title}"><div class="summary-top">${title}${icon(ic)}</div><div class="summary-value">${value}</div><p class="${cls}">${esc(sub)}</p></article>`,
    )
    .join("");
}
function hosts() {
  $("host-count").textContent = snapshot.hosts.length;
  $("hosts").innerHTML = snapshot.hosts
    .map((h) => {
      const mem = h.memory || {},
        memPct = mem.total ? (mem.used / mem.total) * 100 : 0,
        load = h.load?.[0],
        loadPct = load != null ? (load / (h.cores || 1)) * 100 : 0;
      const lastKnown = usingLastKnown(),
        state = !h.online
          ? "failed"
          : lastKnown
            ? "stale"
            : h.warnings.length
              ? "warning"
              : "running",
        label = !h.online
          ? "Offline"
          : lastKnown
            ? "Last known"
            : h.warnings.length
              ? "Partial"
              : "Online";
      return `<article class="host-card" tabindex="0" role="button" data-host="${esc(h.id)}" aria-label="${esc(h.name)}"><div class="host-header"><span class="host-icon">${icon(h.role?.toLowerCase().includes("storage") ? "storage" : "host")}</span><div><h3>${esc(h.name)}</h3><small>${esc(h.role)}</small></div>${pill(state, label)}</div><div class="host-stats"><div><div class="metric-label">Load <strong>${load != null ? load.toFixed(2) : "—"}</strong></div>${bar(loadPct)}<div class="metric-sub">1m · ${esc(h.cores || "—")} cores</div></div><div><div class="metric-label">Memory <strong>${mem.total ? Math.round(memPct) + "%" : "—"}</strong></div>${bar(memPct, memPct >= 90 ? "warning" : "")}<div class="metric-sub">${humanBytes(mem.used)} / ${humanBytes(mem.total)}</div></div></div><div class="host-footer"><span>${h.online && !lastKnown ? duration(h.uptime) : "Last seen " + ago(h.collectedAt)} · ${h.services.length} services</span><span>↗</span></div>${!h.online ? `<p class="host-warning">Offline${h.collectedAt ? " · Last known " + date(h.collectedAt) : ""}</p>` : h.warnings.length ? `<p class="host-warning">${esc(h.warnings.join(" · "))}</p>` : ""}</article>`;
    })
    .join("");
  setBars();
}
function attention() {
  const issues = [];
  for (const h of snapshot.hosts) {
    if (!h.online)
      issues.push([
        h.name,
        h.collectedAt ? "Last known " + date(h.collectedAt) : "Offline",
        h.name,
        "failed",
        h,
        "hosts",
      ]);
    for (const s of h.services.filter((s) => s.state === "failed"))
      issues.push([
        s.name,
        s.result || s.detail,
        h.name,
        "failed",
        { ...s, hostId: h.id },
        "services",
      ]);
    for (const d of h.disks.filter((d) => d.percent >= 85))
      issues.push([
        `${d.mount} · ${d.percent}%`,
        `${humanBytes(d.available)} free`,
        h.name,
        "warning",
        { ...d, hostId: h.id },
        "disks",
      ]);
    for (const b of h.backups.filter((b) =>
      ["stale", "unknown"].includes(b.state),
    ))
      issues.push([
        b.name,
        b.state,
        h.name,
        "warning",
        { ...b, hostId: h.id },
        "backups",
      ]);
    for (const w of h.warnings)
      issues.push(["Partial", w, h.name, "warning", h, "hosts"]);
  }
  $("attention-count").textContent = issues.length;
  attentionRows = issues;
  $("attention").innerHTML = issues.length
    ? issues
        .map(
          ([title, desc, host, level], i) =>
            `<div class="attention-row" role="button" tabindex="0" data-detail-index="${i}"><span class="attention-symbol ${level}" aria-hidden="true">!</span><div class="attention-copy"><strong>${esc(title)}</strong><p>${esc(desc)}</p></div><span class="attention-host">${esc(host)} ↗</span></div>`,
        )
        .join("")
    : '<div class="all-good">✓ Clear</div>';
}
function table(headers, body) {
  return `<table><thead><tr>${headers.map((h) => `<th scope="col">${h}</th>`).join("")}</tr></thead><tbody>${body}</tbody></table>`;
}
function empty() {
  return '<div class="empty">No matches</div>';
}
function inventory() {
  const view = current === "overview" ? "services" : current,
    key = {
      services: "services",
      schedules: "schedules",
      backups: "backups",
      storage: "disks",
    }[view];
  const titles = {
    services: ["Services", ""],
    schedules: ["Schedules", ""],
    backups: ["Backups", ""],
    storage: ["Filesystems", ""],
  };
  [$("inventory-title").textContent, $("inventory-description").textContent] =
    titles[view];
  $("kind-filter").hidden = view !== "services";
  $("status-filter").parentElement.hidden = !["services", "backups"].includes(
    view,
  );
  $("search").placeholder = "Search";
  const search = $("search").value.toLowerCase(),
    status = $("status-filter").value;
  let rows = rowsFor(key).filter((r) =>
    [r.name, r.description, r.host, r.mount, r.device, r.target].some((x) =>
      String(x || "")
        .toLowerCase()
        .includes(search),
    ),
  );
  if (["services", "backups"].includes(view) && status !== "all")
    rows = rows.filter((r) => r.state === status);
  if (view === "services" && kind !== "all")
    rows = rows.filter((r) => r.kind === kind);
  if (view === "services") {
    const order = {
      failed: 0,
      running: 1,
      completed: 2,
      stopped: 3,
      unknown: 4,
    };
    rows.sort(
      (a, b) =>
        (order[a.state] ?? 5) - (order[b.state] ?? 5) ||
        a.name.localeCompare(b.name),
    );
  }
  if (view === "schedules")
    rows.sort((a, b) => (a.next || Infinity) - (b.next || Infinity));
  visibleRows = rows.map((r) => ({ ...r, category: key }));
  $("result-count").textContent = `${rows.length}`;
  const stale = (r) =>
    !r.hostOnline ? ' <span class="pill stale">Last known</span>' : "";
  let content = "";
  if (view === "services")
    content = table(
      ["Service", "Host", "Status", "Type / scope", "Detail"],
      rows
        .map(
          (r, i) =>
            `<tr><td class="name"><button class="name-button" data-detail="${i}"><span class="type-icon">${icon(r.kind)}</span>${esc(r.name)}</button></td><td class="mono">${esc(r.host)}${stale(r)}</td><td>${pill(r.state)}</td><td>${esc(r.kind === "docker" ? "Container" : r.scope + " systemd")}</td><td>${esc(r.detail)}</td></tr>`,
        )
        .join(""),
    );
  if (view === "schedules")
    content = table(
      ["Schedule", "Host", "Next", "Last", "Scope"],
      rows
        .map(
          (r, i) =>
            `<tr><td class="name"><button class="name-button" data-detail="${i}">${esc(r.name)}</button>${r.kind === "cron" ? `<small class="mono">${esc(r.schedule)}</small>` : ""}</td><td class="mono">${esc(r.host)}${stale(r)}</td><td title="${esc(date(r.next))}">${r.kind === "cron" ? "—" : r.next ? esc(ago(r.next)) : "Unscheduled"}</td><td title="${esc(date(r.last))}">${esc(ago(r.last))}</td><td>${esc(r.kind + " · " + r.scope)}</td></tr>`,
        )
        .join(""),
    );
  if (view === "backups")
    content = table(
      ["Backup", "Host", "Status", "Last", "Storage", "Verification"],
      rows
        .map(
          (r, i) =>
            `<tr><td class="name"><button class="name-button" data-detail="${i}">${esc(r.name)}</button></td><td class="mono">${esc(r.host)}${stale(r)}</td><td>${pill(r.state)}</td><td title="${esc(date(r.last))}">${esc(ago(r.last))}</td><td title="${esc(r.storage ? date(r.storage.measuredAt) : "Not measured")}"><span class="backup-usage">${humanBytes(r.storage?.bytes)}</span>${r.storage ? `<small>${esc(r.storage.label)}</small>` : ""}</td><td><span class="pill unknown" title="Unit exit or artifact recency only. Restore integrity has not been verified.">Unverified</span></td></tr>`,
        )
        .join(""),
    );
  if (view === "storage")
    content =
      '<div class="storage-grid">' +
      rows
        .map(
          (r, i) =>
            `<article class="disk-card" role="button" tabindex="0" data-detail="${i}" aria-label="${esc(r.mount)}"><div class="disk-top"><h3>${esc(r.mount)}</h3><span class="pill ${r.percent >= 85 ? "warning" : "unknown"}">${r.percent}%</span></div>${bar(r.percent, r.percent >= 85 ? "warning" : "")}<div class="disk-bottom"><span>${humanBytes(r.used)} used</span><span>${humanBytes(r.available)} free</span></div><p class="disk-device">${esc(r.host)}${!r.hostOnline ? " · last known" : ""} · ${esc(r.type)} · ${humanBytes(r.total)}<br>${esc(r.device)}</p></article>`,
        )
        .join("") +
      "</div>";
  $("inventory-content").innerHTML = rows.length ? content : empty();
  setBars();
}
function render() {
  if (!snapshot) return;
  navigation();
  summary();
  hosts();
  attention();
  inventory();
  const brand = snapshot.branding || {};
  brandName = brand.name || "Yagura";
  $("wordmark").textContent = brand.wordmark || brandName.toLowerCase();
  $("brand-link").setAttribute("aria-label", brandName + " home");
  document.title = `${brandName} · ${views[current][0]}`;
  $("mode").textContent = snapshot.demo ? "Demo" : "Live";
  renderedLastKnown = usingLastKnown();
  renderFreshness();
}
function renderFreshness() {
  renderDetailFreshness();
  if (!snapshot) {
    setText("connection-text", connectionLost ? "Disconnected" : "Connecting");
    $("connection-dot").className = "status-dot warning";
    return;
  }
  const allOnline =
      snapshot.hosts.length > 0 && snapshot.hosts.every((h) => h.online),
    partial = snapshot.hosts.some((h) => h.warnings.length),
    stale = snapshotIsOld();
  $("connection-dot").className =
    "status-dot " +
    (allOnline && !partial && !stale && !connectionLost ? "" : "warning");
  setText(
    "connection-text",
    connectionLost
      ? "Disconnected"
      : stale
        ? "Stale"
        : snapshot.demo
          ? "Synthetic"
          : !snapshot.updatedAt
            ? "Collecting"
            : !allOnline
              ? "Offline"
              : partial
                ? "Partial"
                : "Connected",
  );
  setText(
    "last-updated",
    `${ago(snapshot.updatedAt)} · ${snapshot.refreshSeconds}s`,
  );
}
function changeView(view) {
  if (!views[view]) return;
  current = view;
  const [label, title, desc] = views[view];
  $("breadcrumb").textContent = label;
  $("page-title").textContent = title;
  $("page-description").textContent = desc;
  document.title = `${brandName} · ${label}`;
  $("hosts-section").hidden = view !== "overview";
  $("attention-section").hidden = view !== "overview";
  $("search").value = "";
  $("status-filter").value = "all";
  navigation();
  if (snapshot) inventory();
}
async function refresh() {
  if (fetching) return;
  fetching = true;
  $("refresh").disabled = true;
  try {
    const response = await fetch("/api/snapshot", {
      cache: "no-store",
      signal: AbortSignal.timeout(12000),
    });
    if (!response.ok) throw new Error("Server returned " + response.status);
    const next = await response.json();
    if (!Array.isArray(next.hosts)) throw new Error("Invalid snapshot");
    snapshot = next;
    connectionLost = false;
    const selected = $("host-filter").value;
    $("host-filter").innerHTML =
      '<option value="all">All hosts</option>' +
      snapshot.hosts
        .map((h) => `<option value="${esc(h.id)}">${esc(h.name)}</option>`)
        .join("");
    if (snapshot.hosts.some((h) => h.id === selected))
      $("host-filter").value = selected;
    $("error").hidden = true;
    render();
  } catch (error) {
    connectionLost = true;
    if ($("error").hidden) $("error").hidden = false;
    setText(
      "error",
      snapshot ? "Disconnected · Last known snapshot" : "Disconnected",
    );
    render();
    renderFreshness();
  } finally {
    fetching = false;
    $("refresh").disabled = false;
  }
}
$("navigation").addEventListener("click", (e) => {
  const b = e.target.closest("[data-view]");
  if (b) changeView(b.dataset.view);
});
$("hosts").addEventListener("click", (e) => {
  const b = e.target.closest("[data-host]");
  if (b) {
    const h = snapshot.hosts.find((h) => h.id === b.dataset.host);
    openDetail({ ...h, hostId: h.id }, "hosts");
  }
});
$("refresh").addEventListener("click", refresh);
for (const id of ["search", "host-filter", "status-filter"])
  $(id).addEventListener(id === "search" ? "input" : "change", () => {
    if (snapshot) inventory();
  });
$("kind-filter").addEventListener("click", (e) => {
  const b = e.target.closest("[data-kind]");
  if (!b) return;
  kind = b.dataset.kind;
  for (const button of $("kind-filter").querySelectorAll("button"))
    button.classList.toggle("selected", button === b);
  if (snapshot) inventory();
});
$("inventory-content").addEventListener("click", (e) => {
  const b = e.target.closest("[data-detail]");
  if (!b) return;
  const r = visibleRows[Number(b.dataset.detail)];
  if (r) openDetail(r, r.category);
});
$("attention").addEventListener("click", (e) => {
  const b = e.target.closest("[data-detail-index]");
  if (!b) return;
  const item = attentionRows[Number(b.dataset.detailIndex)];
  openDetail({ ...item[4], hostId: item[4].hostId || item[4].id }, item[5]);
});
$("summary").addEventListener("click", (e) => {
  const b = e.target.closest("[data-card-view]");
  if (b) changeView(b.dataset.cardView);
});
for (const id of ["hosts", "inventory-content", "attention", "summary"])
  $(id).addEventListener("keydown", (e) => {
    if (
      (e.key === "Enter" || e.key === " ") &&
      e.target.matches('[role="button"]')
    ) {
      e.preventDefault();
      e.target.click();
    }
  });
function detailsList(entries) {
  return `<dl class="diagnostic-grid">${entries
    .filter(([, v]) => v !== undefined && v !== null && v !== "")
    .map(
      ([k, v]) =>
        `<dt>${esc(k)}</dt><dd>${esc(typeof v === "object" ? JSON.stringify(v) : v)}</dd>`,
    )
    .join("")}</dl>`;
}
function plot(samples) {
  const values = samples
    .map((s) => s.load?.[0])
    .filter((n) => Number.isFinite(n));
  if (values.length < 2) return "";
  const max = Math.max(...values, 1),
    points = values
      .map(
        (n, i) => `${(i / (values.length - 1)) * 700},${70 - (n / max) * 60}`,
      )
      .join(" ");
  return `<svg class="sparkline" viewBox="0 0 700 80" preserveAspectRatio="none" role="img" aria-label="One-minute load history"><polyline points="${points}" fill="none" stroke="currentColor" stroke-width="2" vector-effect="non-scaling-stroke"/></svg><p class="host-chart-label">Load · ${esc(ago(samples[0].time))} — ${esc(ago(samples.at(-1).time))}</p>`;
}
function renderDetailFreshness() {
  const banner = $("detail-freshness");
  if (!banner || !detailContext) return;
  const old =
    detailContext.collectedAt &&
    Date.now() / 1000 - detailContext.collectedAt >
      (snapshot?.refreshSeconds || 30) * 3;
  const label = !detailContext.online
    ? "Offline · Last known"
    : usingLastKnown() || old
      ? "Last known"
      : "";
  setText("detail-freshness", label);
  banner.hidden = !label;
}
async function openDetail(row, category) {
  resetAsk();
  detailContext = null;
  const requestId = ++detailRequest,
    name = category === "hosts" ? row.id : row.name || row.mount,
    hostId = row.hostId || row.id;
  $("detail-title").textContent = row.name || row.mount || row.id;
  $("detail-body").innerHTML =
    '<div class="detail-loading" role="status">Loading…</div>';
  if (!$("detail").open) $("detail").showModal();
  try {
    const query = new URLSearchParams({
      host: hostId,
      category,
      name,
      scope: row.scope || "",
    });
    const response = await fetch("/api/detail?" + query, {
      signal: AbortSignal.timeout(30000),
      cache: "no-store",
    });
    if (!response.ok) throw new Error("Unavailable");
    const data = await response.json();
    if (requestId !== detailRequest || !$("detail").open) return;
    detailContext = data;
    const item = data.item,
      annotation = item.annotation || {},
      fields = data.diagnostics.fields || {};
    const entries = [
      ["Host", data.host],
      [
        "Status",
        category === "hosts"
          ? item.online
            ? "online"
            : "offline"
          : category === "disks"
            ? "Mounted"
            : category === "schedules"
              ? item.kind === "cron" || item.next
                ? "Scheduled"
                : "Unscheduled"
              : item.state || "unknown",
      ],
      ["Scope", item.scope],
      ["Purpose", annotation.purpose || item.description],
      ["Notes", annotation.notes],
      ["Result", item.result],
      ["Exit", item.exitCode],
      ["Detail", item.detail],
      ["Enabled", item.enabled],
      ["Since", item.since],
      [
        "Last",
        item.last
          ? date(item.last)
          : item.lastExit
            ? date(item.lastExit)
            : null,
      ],
      ["Next", item.next ? date(item.next) : null],
      ["Target", item.target],
      ["Schedule", item.schedule],
      ["Collected", date(data.collectedAt)],
    ];
    if (category === "hosts")
      entries.push(
        ["Role", item.role],
        ["Uptime", duration(item.uptime)],
        ["Cores", item.cores],
        ["Load", item.load?.join(" / ")],
        [
          "Memory",
          `${humanBytes(item.memory?.used)} / ${humanBytes(item.memory?.total)}`,
        ],
        ["Services", item.services.length],
        ["Schedules", item.schedules.length],
        ["Filesystems", item.disks.length],
      );
    if (category === "disks")
      entries.push(
        ["Device", item.device],
        ["Mount", item.mount],
        ["Filesystem", item.type],
        ["Capacity", humanBytes(item.total)],
        ["Used", humanBytes(item.used)],
        ["Available", humanBytes(item.available)],
        ["Utilization", item.percent + "%"],
      );
    if (category === "backups")
      entries.push(
        ["Storage", humanBytes(item.storage?.bytes)],
        ["Destination", item.storage?.label],
        [
          "Measured",
          item.storage ? date(item.storage.measuredAt) : "Not measured",
        ],
        ["Verification", "Unverified"],
        [
          "Evidence",
          item.scope === "artifact" ? "Artifact recency" : "Unit exit result",
        ],
      );
    const fieldEntries = Object.entries(fields).map(([key, value]) => [
      key,
      /MemoryCurrent/.test(key) && Number(value) < 1e18
        ? humanBytes(Number(value))
        : key === "CPUUsageNSec" && Number(value) < 1e18
          ? (Number(value) / 1e9).toFixed(2) + "s"
          : value,
    ]);
    const cause =
      item.state === "failed"
        ? fields.oomKilled
          ? "OOM killed"
          : String(
                fields.ExecMainStatus || fields.exitCode || item.exitCode || "",
              ) === "203"
            ? "Executable unavailable"
            : item.result || "Failed"
        : null;
    const runtime = data.diagnostics.error
      ? `<p class="detail-error">${esc(data.diagnostics.error)}</p>`
      : fieldEntries.length
        ? detailsList(fieldEntries)
        : '<p class="detail-error">Unavailable</p>';
    const events = data.history.events || [],
      history =
        plot(data.history.samples || []) +
        (events.length
          ? events
              .map(
                (e) =>
                  `<div class="event">${pill(e.state)} ${esc(e.result || "")}<div class="event-time">${esc(date(e.time))}</div></div>`,
              )
              .join("")
          : '<p class="detail-error">No transitions recorded</p>');
    const repo = /^https:\/\//.test(annotation.repository || "")
      ? `<a class="button" href="${esc(annotation.repository)}" target="_blank" rel="noreferrer">Repository ↗</a>`
      : "";
    $("detail-body").innerHTML =
      `<p id="detail-freshness" class="detail-error" hidden></p><div class="detail-tabs" role="tablist" aria-label="Details"><button id="tab-summary" class="selected" role="tab" aria-selected="true" aria-controls="panel-summary" tabindex="0" data-panel="summary">Summary</button><button id="tab-runtime" role="tab" aria-selected="false" aria-controls="panel-runtime" tabindex="-1" data-panel="runtime">Runtime</button><button id="tab-history" role="tab" aria-selected="false" aria-controls="panel-history" tabindex="-1" data-panel="history">History</button></div><div id="panel-summary" role="tabpanel" aria-labelledby="tab-summary" tabindex="0" data-detail-panel="summary">${cause ? `<p class="detail-error">${esc(cause)}</p>` : ""}${detailsList(entries)}${repo}</div><div id="panel-runtime" role="tabpanel" aria-labelledby="tab-runtime" tabindex="0" data-detail-panel="runtime" hidden>${runtime}${(data.diagnostics.warnings || []).map((w) => `<p class="detail-error">${esc(w)}</p>`).join("")}</div><div id="panel-history" role="tabpanel" aria-labelledby="tab-history" tabindex="0" data-detail-panel="history" hidden>${history}</div>`;
    renderDetailFreshness();
    if (category === "services" && snapshot?.ask?.enabled)
      mountAsk({ host: hostId, category, name, scope: row.scope || "" });
  } catch (error) {
    if (requestId === detailRequest)
      $("detail-body").innerHTML = '<p class="detail-error">Unavailable</p>';
  }
}
function selectDetailTab(b) {
  for (const tab of $("detail-body").querySelectorAll("[data-panel]")) {
    const selected = tab === b;
    tab.classList.toggle("selected", selected);
    tab.setAttribute("aria-selected", String(selected));
    tab.tabIndex = selected ? 0 : -1;
  }
  for (const panel of $("detail-body").querySelectorAll("[data-detail-panel]"))
    panel.hidden = panel.dataset.detailPanel !== b.dataset.panel;
  if (b.dataset.panel === "ask" && askState) {
    if (!askState.started)
      submitAsk(
        "What is this service for, and what does its current state tell us?",
        true,
      );
    $("ask-question").focus();
  }
}
function resetAsk() {
  askState?.controller?.abort();
  askState = null;
}
function mountAsk(selection) {
  askState = {
    selection,
    conversation: crypto.randomUUID(),
    started: false,
    busy: false,
    controller: null,
  };
  const tab = document.createElement("button");
  tab.id = "tab-ask";
  tab.dataset.panel = "ask";
  tab.setAttribute("role", "tab");
  tab.setAttribute("aria-selected", "false");
  tab.setAttribute("aria-controls", "panel-ask");
  tab.tabIndex = -1;
  tab.textContent = "Ask";
  $("detail-body").querySelector("[role=tablist]").append(tab);
  const panel = document.createElement("div");
  panel.id = "panel-ask";
  panel.dataset.detailPanel = "ask";
  panel.hidden = true;
  panel.setAttribute("role", "tabpanel");
  panel.setAttribute("aria-labelledby", "tab-ask");
  panel.innerHTML =
    '<div id="ask-transcript" class="ask-transcript" role="log" aria-label="Conversation"></div><form id="ask-form" class="ask-form"><textarea id="ask-question" rows="2" maxlength="2000" required placeholder="Ask" aria-label="Question"></textarea><button id="ask-send" class="button" type="submit">Send</button></form>';
  $("detail-body").append(panel);
  $("ask-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const message = $("ask-question").value.trim();
    if (message && !askState?.busy) {
      $("ask-question").value = "";
      submitAsk(message);
    }
  });
  $("ask-question").addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      if (!askState?.busy) $("ask-form").requestSubmit();
    }
  });
}
async function submitAsk(message, implicit = false) {
  const state = askState;
  if (!state || state.busy) return;
  state.started = state.busy = true;
  state.controller = new AbortController();
  $("ask-send").disabled = true;
  const transcript = $("ask-transcript");
  if (!implicit) {
    const question = document.createElement("p");
    question.className = "ask-question";
    question.textContent = message;
    transcript.append(question);
  }
  const article = document.createElement("article");
  article.className = "ask-answer";
  const status = document.createElement("p");
  status.setAttribute("role", "status");
  status.className = "section-note";
  status.textContent = "Thinking…";
  article.append(status);
  transcript.append(article);
  while (transcript.children.length > 14) transcript.firstElementChild.remove();
  try {
    const response = await fetch("/api/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Yagura-Ask": "1" },
      body: JSON.stringify({
        selection: state.selection,
        message,
        conversation: state.conversation,
      }),
      signal: AbortSignal.any([
        state.controller.signal,
        AbortSignal.timeout(130000),
      ]),
    });
    const result = await response.json();
    if (askState !== state) return;
    if (!response.ok) throw new Error(result.error || "Ask unavailable");
    article.replaceChildren();
    const answer = document.createElement("p");
    answer.textContent = result.answer;
    article.append(answer);
    for (const [label, values] of [
      ["Unknown", result.unknowns],
      ["Checks", result.nextChecks],
    ]) {
      if (!values?.length) continue;
      const heading = document.createElement("h3"),
        list = document.createElement("ul");
      heading.textContent = label;
      for (const value of values) {
        const li = document.createElement("li");
        li.textContent = value;
        list.append(li);
      }
      article.append(heading, list);
    }
    const sources = document.createElement("div");
    sources.className = "ask-sources";
    for (const source of result.sources || []) {
      if (source.view === "source" && source.excerpt?.lines?.length) {
        const details = document.createElement("details"),
          summary = document.createElement("summary"),
          pre = document.createElement("pre"),
          code = document.createElement("code");
        details.className = "ask-evidence";
        summary.className = "ask-source";
        summary.textContent = source.label;
        summary.title = date(source.observedAt);
        code.textContent = source.excerpt.lines
          .map((line) => `${line.number}  ${line.text}`)
          .join("\n");
        pre.append(code);
        details.append(summary, pre);
        sources.append(details);
        continue;
      }
      if (!["summary", "runtime", "history"].includes(source.view)) continue;
      const button = document.createElement("button");
      button.className = "ask-source";
      button.textContent = source.label;
      button.title = `${source.selection.name} · ${date(source.observedAt)}`;
      button.addEventListener("click", async () => {
        if (
          JSON.stringify(source.selection) !== JSON.stringify(state.selection)
        ) {
          await openDetail(
            {
              hostId: source.selection.host,
              name: source.selection.name,
              scope: source.selection.scope,
            },
            "services",
          );
        }
        const tab = $("tab-" + source.view);
        if (tab) {
          selectDetailTab(tab);
          tab.focus();
        }
      });
      sources.append(button);
    }
    const age = document.createElement("span");
    age.className = "section-note";
    age.textContent = [
      result.demo ? "Demo" : result.stale ? "Last known" : "",
      ago(result.collectedAt),
    ]
      .filter(Boolean)
      .join(" · ");
    sources.append(age);
    article.append(sources);
  } catch (error) {
    if (askState !== state || error.name === "AbortError") return;
    status.className = "detail-error";
    status.setAttribute("role", "alert");
    status.textContent =
      error.name === "TimeoutError" ? "Timed out" : error.message;
    const retry = document.createElement("button");
    retry.className = "ask-source";
    retry.textContent = "Retry";
    retry.addEventListener("click", () => {
      article.remove();
      submitAsk(message, true);
    });
    article.append(retry);
  } finally {
    if (askState === state) {
      state.busy = false;
      $("ask-send").disabled = false;
    }
  }
}
$("detail-body").addEventListener("click", (e) => {
  const b = e.target.closest("[data-panel]");
  if (b) selectDetailTab(b);
});
$("detail-body").addEventListener("keydown", (e) => {
  const b = e.target.closest("[data-panel]");
  if (!b || !["ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)) return;
  const tabs = [...$("detail-body").querySelectorAll("[data-panel]")];
  const next =
    e.key === "Home"
      ? 0
      : e.key === "End"
        ? tabs.length - 1
        : (tabs.indexOf(b) + (e.key === "ArrowRight" ? 1 : -1) + tabs.length) %
          tabs.length;
  e.preventDefault();
  selectDetailTab(tabs[next]);
  tabs[next].focus();
});
$("detail").addEventListener("close", () => {
  resetAsk();
  detailRequest++;
  detailContext = null;
});
$("close-detail").addEventListener("click", () => $("detail").close());
$("detail").addEventListener("click", (e) => {
  if (e.target === $("detail")) {
    const r = $("detail").getBoundingClientRect();
    if (
      e.clientX < r.left ||
      e.clientX > r.right ||
      e.clientY < r.top ||
      e.clientY > r.bottom
    )
      $("detail").close();
  }
});
navigation();
refresh();
setInterval(refresh, 30000);
// Age is wall-clock state, not fetch state. Keep it moving when requests fail.
setInterval(() => {
  if (snapshot && usingLastKnown() !== renderedLastKnown) render();
  else renderFreshness();
}, 10000);
