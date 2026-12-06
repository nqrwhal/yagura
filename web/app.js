"use strict";
const $ = (id) => document.getElementById(id);
const setText = (id, value) => {
  if ($(id) && $(id).textContent !== value) $(id).textContent = value;
};
const esc = (value) =>
  String(value ?? "—").replace(
    /[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c],
  );

const icons = {
  refresh: '<path d="M20 11a8 8 0 1 0-2.3 6M20 4v7h-7"/>',
  search: '<circle cx="10" cy="10" r="6"/><path d="m15 15 6 6"/>',
  ask: '<path d="M12 3a9 9 0 0 0-7.7 13.7L3 21l4.3-1.3A9 9 0 1 0 12 3Z"/><path d="M9.5 9.5a2.5 2.5 0 0 1 5 0c0 1.7-2.5 2-2.5 3.5"/><path d="M12 16h.01"/>',
  topology: '<rect x="3" y="4" width="5" height="6" rx="1"/><rect x="10" y="9" width="5" height="6" rx="1"/><rect x="16" y="4" width="5" height="6" rx="1"/><rect x="16" y="14" width="5" height="6" rx="1"/><path d="M8 7h4v2m3 3h1m-1 0v5h1"/>',
  services: '<path d="m12 3 9 5-9 5-9-5 9-5Zm-9 9 9 5 9-5M3 16l9 5 9-5"/>',
  storage: '<ellipse cx="12" cy="6" rx="8" ry="3"/><path d="M4 6v6c0 4 16 4 16 0V6M4 12v6c0 4 16 4 16 0v-6"/>',
  backups: '<path d="M12 3 4 6v6c0 5 8 9 8 9s8-4 8-9V6l-8-3Z"/><path d="m8 12 3 3 5-6"/>',
  host: '<rect x="4" y="3" width="16" height="7" rx="2"/><rect x="4" y="14" width="16" height="7" rx="2"/><path d="M8 6h.01M8 17h.01M12 6h5M12 17h5"/>',
  docker: '<path d="m12 3 8 4.5v9L12 21l-8-4.5v-9L12 3Z"/><path d="m4 7.5 8 5 8-5M12 12.5V21"/>',
  systemd: '<circle cx="12" cy="12" r="8"/><path d="m10 8 5 4-5 4Z"/>',
  link: '<path d="M9 17H7A5 5 0 0 1 7 7h2m6 0h2a5 5 0 1 1 0 10h-2M8 12h8"/>',
};
const icon = (name) =>
  `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${icons[name] || icons.services}</svg>`;

$("refresh-icon").innerHTML = icon("refresh");
$("ask-icon").innerHTML = icon("ask");
$("search-icon").innerHTML = icon("search");
$("topo-search-icon").innerHTML = icon("search");

const views = {
  topology: ["Topology", "Infrastructure Map"],
  services: ["Services", "Stacks & Services"],
  storage: ["Storage", "Storage & Fabric"],
  backups: ["Backups", "Backups & Schedules"],
};

let currentView = "topology";
let snapshot = null;
let kindFilter = "all";
let showPlumbing = false;
let showDormant = false;
let edgeFilter = "all";
let selectedNodeId = null;
let hoveredNodeId = null;
let visibleRows = [];
let attentionRows = [];
let fetching = false;
let brandName = "Yagura";
let detailRequest = 0;
let connectionLost = false;
let renderedLastKnown = false;
let detailContext = null;
let currentSelection = null;
let askState = null;
let drawFrame = 0;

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
  const d = typeof value === "number" ? new Date(value * 1000) : new Date(value);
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
  return d ? d.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) : "Not reported";
};

const pill = (state, label) => {
  const cls = ["running", "completed", "failed", "stopped", "unknown", "stale", "warning"].includes(state)
    ? state
    : "unknown";
  const text =
    label ||
    { completed: "Completed", running: "Running", failed: "Failed", stopped: "Stopped", unknown: "Unknown", stale: "Stale", warning: "Partial" }[state] ||
    state;
  return `<span class="pill ${cls}"><span class="status-dot"></span>${esc(text)}</span>`;
};

const meterSvg = (pct, status = "ok") => {
  const w = Math.max(0, Math.min(100, Number(pct) || 0)).toFixed(1);
  return `<svg class="meter-svg" viewBox="0 0 100 6" preserveAspectRatio="none" aria-hidden="true"><rect class="meter-track" x="0" y="0" width="100" height="6" rx="3"/><rect class="meter-fill ${status}" x="0" y="0" width="${w}" height="6" rx="3"/></svg>`;
};

function snapshotIsOld() {
  return Boolean(
    snapshot?.updatedAt &&
      Date.now() / 1000 - snapshot.updatedAt > (snapshot.refreshSeconds || 30) * 3,
  );
}

function usingLastKnown() {
  return (
    connectionLost ||
    snapshotIsOld() ||
    (snapshot?.hosts || []).some((h) => !h.online)
  );
}

function renderNavigation() {
  const topo = snapshot?.topology || {};
  const counts = snapshot
    ? {
        topology: topo.summary ? `${topo.summary.activeStacks}` : undefined,
        services: snapshot.hosts.reduce(
          (n, h) => n + h.services.filter((s) => !s.plumbing || showPlumbing).length,
          0,
        ),
        storage: snapshot.hosts.reduce(
          (n, h) => n + h.disks.filter((d) => !["/boot", "/boot/efi", "/overlay", "/mnt/factory"].includes(d.mount) || d.percent >= 85).length,
          0,
        ),
        backups: snapshot.hosts.reduce(
          (n, h) => n + h.backups.filter((b) => !b.plumbing || b.state === "failed").length,
          0,
        ),
      }
    : {};
  $("navigation").innerHTML = Object.entries(views)
    .map(
      ([key, [label]]) =>
        `<button class="nav-button ${currentView === key ? "active" : ""}" data-view="${key}" ${currentView === key ? 'aria-current="page"' : ""}>
          <span class="nav-icon">${icon(key)}</span>
          <span>${esc(label)}</span>
          ${counts[key] !== undefined ? `<span class="nav-number">${counts[key]}</span>` : ""}
        </button>`,
    )
    .join("");
}

function renderSidebarHosts() {
  if (!snapshot) return;
  $("sidebar-hosts").innerHTML = snapshot.hosts
    .map((h) => {
      const mem = h.memory || {};
      const memPct = mem.total ? Math.round((mem.used / mem.total) * 100) : 0;
      const load = h.load?.[0];
      const dotCls = !h.online ? "failed" : h.warnings?.length ? "warning" : "";
      return `<button class="mini-host" data-host-inspect="${esc(h.id)}">
        <div class="mini-host-top">
          <span>${esc(h.name)}</span>
          <span class="status-dot ${dotCls}"></span>
        </div>
        ${meterSvg(memPct, memPct >= 88 ? "warning" : "ok")}
        <div class="mini-host-meta">
          <span>Load ${load != null ? load.toFixed(2) : "—"}</span>
          <span>RAM ${memPct}%</span>
        </div>
      </button>`;
    })
    .join("");
}

function renderStatusRibbon() {
  if (!snapshot) return;
  const s = snapshot.topology?.summary || {};
  const hostsOk = s.hostsOnline === s.hostsTotal && !usingLastKnown();
  const linkCls = s.linkState === "failed" ? "danger-text" : s.linkState === "warning" ? "warning-text" : "positive";
  const storageAlerts = s.diskAlerts || 0;
  const failedCount = s.failedCount || 0;
  const cards = [
    ["Hosts", `${s.hostsOnline ?? 0}<span>/ ${s.hostsTotal ?? 0}</span>`, hostsOk ? "All online" : "Check connectivity", "host", hostsOk ? "positive" : "warning-text", "topology"],
    ["Stacks & Containers", `${s.containersRunning ?? 0}<span>/ ${s.containersTotal ?? 0}</span>`, `${s.activeStacks ?? 0} active · ${s.dormantStacks ?? 0} dormant`, "docker", "positive", "services"],
    ["10GbE Fabric", s.linkState === "running" ? "UP" : (s.linkState || "—").toUpperCase(), s.linkSummary || "Direct storage", "link", linkCls, "storage"],
    ["Storage Pools", `${storageAlerts}`, storageAlerts ? `${storageAlerts} disk ≥85%` : "All pools healthy", "storage", storageAlerts ? "warning-text" : "positive", "storage"],
    ["Backups & Alerts", `${s.backupsHealthy ?? 0}<span>/ ${s.backupsTotal ?? 0}</span>`, failedCount ? `${failedCount} alert${failedCount > 1 ? "s" : ""}` : "All pipelines clear", "backups", failedCount ? "danger-text" : "positive", "backups"],
  ];
  $("status-ribbon").innerHTML = cards
    .map(
      ([label, val, sub, ic, cls, target]) =>
        `<button class="ribbon-card" data-ribbon-view="${target}">
          <div class="ribbon-top"><span>${esc(label)}</span>${icon(ic)}</div>
          <div class="ribbon-val">${val}</div>
          <div class="ribbon-sub ${cls}">${esc(sub)}</div>
        </button>`,
    )
    .join("");
}

function computeNeighborhood(focusId) {
  const topo = snapshot?.topology;
  if (!topo || !focusId) return null;
  const edges = topo.edges || [];
  const nodes = topo.nodes || [];
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const activeEdges = new Set();
  const activeNodes = new Set([focusId]);

  for (const e of edges) {
    if (edgeFilter !== "all" && e.kind !== edgeFilter) continue;
    if (e.from === focusId || e.to === focusId) {
      activeEdges.add(e.id);
      activeNodes.add(e.from);
      activeNodes.add(e.to);
    }
  }

  // Trace stack -> link -> consumed disk cleanly using disk.consumers
  const focusNode = byId.get(focusId);
  if (focusNode?.nodeType === "stack" && (edgeFilter === "all" || edgeFilter === "storage")) {
    const consumedDisks = new Set(
      nodes
        .filter((n) => n.nodeType === "disk" && (n.consumers || []).some((c) => c.stackId === focusId))
        .map((n) => n.id),
    );
    for (const e of edges) {
      if (e.kind === "storage" && activeNodes.has(e.from) && consumedDisks.has(e.to)) {
        activeEdges.add(e.id);
        activeNodes.add(e.to);
      }
    }
  }
  if (focusNode?.nodeType === "disk" && (edgeFilter === "all" || edgeFilter === "storage")) {
    const consumerStacks = new Set((focusNode.consumers || []).map((c) => c.stackId));
    for (const e of edges) {
      if (e.kind === "storage" && consumerStacks.has(e.from) && activeNodes.has(e.to)) {
        activeEdges.add(e.id);
        activeNodes.add(e.from);
      }
    }
  }

  return { activeNodes, activeEdges };
}

function nodeMatchesSearch(n, q) {
  if (!q) return true;
  if ([n.label, n.subtitle, n.description, n.hostName].some((v) => String(v || "").toLowerCase().includes(q))) {
    return true;
  }
  if ((n.endpoints || []).some((e) => JSON.stringify(e).toLowerCase().includes(q))) return true;
  if ((n.members || []).some((m) =>
    `${m.name} ${m.description} ${(m.ports || []).join(" ")} ${(m.mounts || []).map((x) => x.source).join(" ")}`
      .toLowerCase()
      .includes(q),
  )) {
    return true;
  }
  if ((n.consumers || []).some((c) => `${c.name} ${c.source}`.toLowerCase().includes(q))) return true;
  return false;
}

function renderTopology() {
  const topo = snapshot?.topology;
  if (!topo) return;
  const query = $("topo-search").value.trim().toLowerCase();
  const nodes = topo.nodes || [];
  const dormantCount = nodes.filter((n) => n.dormant && !showDormant && n.state !== "failed").length;
  $("toggle-dormant").textContent = showDormant ? "Hide Dormant" : `Show Dormant (${dormantCount})`;
  $("toggle-dormant").setAttribute("aria-pressed", String(showDormant));
  $("topo-clear").hidden = !selectedNodeId && !query && edgeFilter === "all";

  const focusId = hoveredNodeId || selectedNodeId;
  const neighborhood = computeNeighborhood(focusId);

  $("topology-columns").innerHTML = topo.lanes
    .map((lane) => {
      const laneNodes = nodes.filter((n) => {
        if (n.lane !== lane.id) return false;
        if (n.dormant && !showDormant && !query && n.state !== "failed") return false;
        return nodeMatchesSearch(n, query);
      });
      const cardsHtml = laneNodes
        .map((n) => {
          const isSelected = selectedNodeId === n.id;
          const isConnected = neighborhood && neighborhood.activeNodes.has(n.id) && !isSelected;
          const isDimmed = neighborhood && !neighborhood.activeNodes.has(n.id);
          const classes = [
            "topo-node",
            `state-${n.state || "unknown"}`,
            n.nodeType === "link" ? "node-link" : "",
            isSelected ? "is-selected" : "",
            isConnected ? "is-connected" : "",
            isDimmed ? "is-dimmed" : "",
          ]
            .filter(Boolean)
            .join(" ");

          let extra = "";
          if (n.nodeType === "disk" && n.metrics) {
            const pct = n.metrics.percent || 0;
            extra += meterSvg(pct, pct >= 85 ? "warning" : "ok");
            extra += `<div class="topo-node-sub">${humanBytes(n.metrics.used)} / ${humanBytes(n.metrics.total)} · ${(n.consumers || []).length} mounts</div>`;
          } else if (n.nodeType === "backup" || n.nodeType === "snapshot" || n.nodeType === "offsite" || n.nodeType === "watchdog") {
            const meta = [n.metrics?.last ? ago(n.metrics.last) : null, n.metrics?.bytes ? humanBytes(n.metrics.bytes) : null].filter(Boolean);
            if (meta.length) extra += `<div class="topo-node-sub">${esc(meta.join(" · "))}</div>`;
          } else if (n.nodeType === "stack" && n.members?.length) {
            const visibleMembers = n.members.slice(0, 6);
            extra += `<div class="member-chips">${visibleMembers
              .map(
                (m) =>
                  `<button class="member-chip ${esc(m.state)}" data-member-host="${esc(m.host)}" data-member-name="${esc(m.name)}" data-member-scope="${esc(m.scope)}" title="${esc(m.name + " · " + m.detail)}"><span class="status-dot"></span><span>${esc(m.composeService || m.name)}</span></button>`,
              )
              .join("")}${n.members.length > 6 ? `<span class="badge">+${n.members.length - 6}</span>` : ""}</div>`;
          }

          const badgesHtml = (n.badges || []).length
            ? `<div class="topo-badges">${n.badges
                .slice(0, 4)
                .map((b) => `<span class="badge ${esc(b.kind)}">${esc(b.label)}</span>`)
                .join("")}</div>`
            : "";

          return `<article class="${classes}" tabindex="0" role="button" data-node-id="${esc(n.id)}" aria-label="${esc(n.label)}">
            <div class="topo-node-top">
              <div>
                <div class="topo-node-title">${esc(n.label)}</div>
                <div class="topo-node-sub">${esc(n.subtitle)}</div>
              </div>
              ${pill(n.state)}
            </div>
            ${badgesHtml}
            ${extra}
          </article>`;
        })
        .join("");

      const dormantNote =
        lane.id === "compute" && dormantCount > 0 && !showDormant && !query
          ? `<div class="dormant-drawer-note">${dormantCount} dormant stacks hidden · click "Show Dormant" to expand</div>`
          : "";

      return `<div class="topo-lane" data-lane="${esc(lane.id)}">
        <div class="lane-header">
          <h2>${esc(lane.title)}</h2>
          <p>${esc(lane.subtitle)}</p>
        </div>
        <div class="lane-nodes">${cardsHtml || '<div class="empty">No matching nodes</div>'}${dormantNote}</div>
      </div>`;
    })
    .join("");

  scheduleDrawEdges();
}

function scheduleDrawEdges() {
  if (drawFrame) cancelAnimationFrame(drawFrame);
  drawFrame = requestAnimationFrame(drawTopologyEdges);
}

function drawTopologyEdges() {
  drawFrame = 0;
  const svg = $("topology-svg");
  const stage = $("topology-stage");
  const cols = $("topology-columns");
  if (!svg || !stage || !cols || $("view-topology").hidden) return;

  const topo = snapshot?.topology;
  if (!topo) {
    svg.replaceChildren();
    return;
  }

  const stageRect = stage.getBoundingClientRect();
  const width = Math.max(cols.scrollWidth + 32, stage.clientWidth);
  const height = Math.max(cols.scrollHeight + 32, stage.clientHeight);
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
  svg.setAttribute("width", String(width));
  svg.setAttribute("height", String(height));

  const nodeEls = new Map();
  for (const el of cols.querySelectorAll("[data-node-id]")) {
    nodeEls.set(el.dataset.nodeId, el);
  }

  const focusId = hoveredNodeId || selectedNodeId;
  const neighborhood = computeNeighborhood(focusId);
  const ns = "http://www.w3.org/2000/svg";
  const frag = document.createDocumentFragment();

  for (const edge of topo.edges || []) {
    if (edgeFilter !== "all" && edge.kind !== edgeFilter) continue;
    const srcEl = nodeEls.get(edge.from);
    const dstEl = nodeEls.get(edge.to);
    if (!srcEl || !dstEl) continue;

    const r1 = srcEl.getBoundingClientRect();
    const r2 = dstEl.getBoundingClientRect();
    const x1L = r1.left - stageRect.left + stage.scrollLeft;
    const x1R = r1.right - stageRect.left + stage.scrollLeft;
    const y1 = r1.top - stageRect.top + r1.height / 2;
    const x2L = r2.left - stageRect.left + stage.scrollLeft;
    const x2R = r2.right - stageRect.left + stage.scrollLeft;
    const y2 = r2.top - stageRect.top + r2.height / 2;

    let d;
    if (Math.abs(x1L - x2L) < 20) {
      // Same column vertical dependency: smooth arc on right edge
      const bulge = x1R + 28;
      d = `M ${x1R} ${y1} C ${bulge} ${y1}, ${bulge} ${y2}, ${x2R} ${y2}`;
    } else if (x1R <= x2L + 4) {
      const dx = Math.max(24, (x2L - x1R) * 0.5);
      d = `M ${x1R} ${y1} C ${x1R + dx} ${y1}, ${x2L - dx} ${y2}, ${x2L} ${y2}`;
    } else {
      // Right-to-left (e.g. protection -> storage volume)
      const dx = Math.max(24, (x1L - x2R) * 0.5);
      d = `M ${x1L} ${y1} C ${x1L - dx} ${y1}, ${x2R + dx} ${y2}, ${x2R} ${y2}`;
    }

    const path = document.createElementNS(ns, "path");
    path.setAttribute("d", d);
    const isHi = neighborhood && neighborhood.activeEdges.has(edge.id);
    const isDim = neighborhood && !isHi;
    const statusCls = edge.state === "failed" ? "edge-failed" : edge.state === "warning" ? "edge-warning" : "";
    path.setAttribute(
      "class",
      ["topo-edge", `edge-${edge.kind}`, statusCls, isHi ? "is-highlighted" : "", isDim ? "is-dimmed" : ""]
        .filter(Boolean)
        .join(" "),
    );
    frag.appendChild(path);
  }
  svg.replaceChildren(frag);
}

function renderAttention() {
  const issues = [];
  for (const h of snapshot.hosts) {
    if (!h.online) issues.push([h.name, h.collectedAt ? "Last known " + date(h.collectedAt) : "Offline", h.name, "failed", h, "hosts"]);
    for (const s of h.services.filter((s) => s.state === "failed")) {
      issues.push([s.name, s.result || s.detail, h.name, "failed", { ...s, hostId: h.id }, "services"]);
    }
    for (const d of h.disks.filter((d) => d.percent >= 85)) {
      issues.push([`${d.mount} · ${d.percent}%`, `${humanBytes(d.available)} free`, h.name, "warning", { ...d, hostId: h.id }, "disks"]);
    }
    for (const b of h.backups.filter((b) => (!b.plumbing || b.state === "failed") && ["failed", "stale", "unknown"].includes(b.state))) {
      issues.push([b.name, `${b.state} · ${b.detail || ""}`, h.name, b.state === "failed" ? "failed" : "warning", { ...b, hostId: h.id }, "backups"]);
    }
    for (const w of h.warnings) issues.push(["Partial Telemetry", w, h.name, "warning", h, "hosts"]);
  }
  $("attention-count").textContent = String(issues.length);
  attentionRows = issues;
  $("attention").innerHTML = issues.length
    ? issues
        .map(
          ([title, desc, host, level], i) =>
            `<div class="attention-row" role="button" tabindex="0" data-detail-index="${i}">
              <span class="attention-symbol ${level}" aria-hidden="true">!</span>
              <div class="attention-copy"><strong>${esc(title)}</strong><p>${esc(desc)}</p></div>
              <span class="attention-host">${esc(host)} ↗</span>
            </div>`,
        )
        .join("")
    : '<div class="all-good">✓ All hosts, storage pools, links, and scheduled backups report healthy telemetry</div>';
}

function selectedHosts() {
  const id = $("host-filter").value;
  return (snapshot?.hosts || []).filter((h) => id === "all" || h.id === id);
}

function rowsFor(category) {
  return selectedHosts().flatMap((h) =>
    (h[category] || []).map((item) => ({ ...item, host: h.name, hostId: h.id, hostOnline: h.online })),
  );
}

function renderInventory() {
  if (!snapshot || currentView === "topology") return;
  const catMap = { services: "services", storage: "disks", backups: "backups" };
  const key = catMap[currentView] || "services";
  const titles = {
    services: ["Stacks & Services", "Curated containers and host services; toggle OS plumbing to inspect distro daemons."],
    storage: ["Storage & Interconnect Fabric", "Host NVMe, dedicated 10GbE link, NAS tiers, and container mount consumers."],
    backups: ["Backups & Schedules", "Local snapshots, restic backups, mirrors, and active host timers."],
  };
  [$("inventory-title").textContent, $("inventory-description").textContent] = titles[currentView];

  $("kind-filter").hidden = currentView !== "services";
  $("status-filter").parentElement.hidden = currentView === "storage";
  const allRows = rowsFor(key);
  const plumbingCount = allRows.filter((r) => r.plumbing).length;
  $("toggle-plumbing").hidden = currentView === "storage" || plumbingCount === 0;
  $("toggle-plumbing").textContent = showPlumbing ? "Hide OS Plumbing" : `OS Plumbing (+${plumbingCount})`;
  $("toggle-plumbing").setAttribute("aria-pressed", String(showPlumbing));

  // Fabric cards in storage view
  if (currentView === "storage") {
    const links = (snapshot.topology?.nodes || []).filter((n) => n.nodeType === "link");
    $("fabric-cards").hidden = links.length === 0;
    $("fabric-cards").innerHTML = links
      .map(
        (ln) =>
          `<article class="fabric-card" role="button" tabindex="0" data-fabric-id="${esc(ln.id)}">
            <div class="disk-top"><h3>${esc(ln.label)}</h3>${pill(ln.state)}</div>
            <div class="topo-node-sub">${esc(ln.subtitle)}</div>
            <div class="topo-badges">${(ln.badges || []).map((b) => `<span class="badge ${esc(b.kind)}">${esc(b.label)}</span>`).join("")}</div>
          </article>`,
      )
      .join("");
  } else {
    $("fabric-cards").hidden = true;
  }

  const search = $("search").value.toLowerCase();
  const status = $("status-filter").value;
  let rows = allRows.filter((r) => {
    if (!showPlumbing && r.plumbing && r.state !== "failed") return false;
    return [r.name, r.description, r.project, r.host, r.mount, r.device, (r.ports || []).join(" ")]
      .some((x) => String(x || "").toLowerCase().includes(search));
  });
  if (currentView !== "storage" && status !== "all") rows = rows.filter((r) => r.state === status);
  if (currentView === "services" && kindFilter !== "all") rows = rows.filter((r) => r.kind === kindFilter);

  if (currentView === "services") {
    const order = { failed: 0, running: 1, completed: 2, stopped: 3, unknown: 4 };
    rows.sort((a, b) => (order[a.state] ?? 5) - (order[b.state] ?? 5) || a.name.localeCompare(b.name));
  }

  visibleRows = rows.map((r) => ({ ...r, category: key }));
  $("result-count").textContent = `${rows.length} shown`;

  let html = "";
  if (currentView === "services") {
    html = rows.length
      ? `<table><thead><tr><th>Service</th><th>Host</th><th>Status</th><th>Stack / Scope</th><th>Ports &amp; Detail</th></tr></thead><tbody>${rows
          .map((r, i) => {
            const stackLbl = r.project ? `<span class="badge">${esc(r.project)}</span>` : esc(r.scope + " systemd");
            const portsHtml = (r.ports || []).slice(0, 2).map((p) => `<span class="badge port">${esc(_shortPort(p))}</span>`).join(" ");
            return `<tr>
              <td class="name"><button class="name-button" data-detail="${i}"><span class="type-icon">${icon(r.kind)}</span><span>${esc(r.name)}</span></button></td>
              <td class="mono">${esc(r.host)}</td>
              <td>${pill(r.state)}</td>
              <td>${stackLbl}</td>
              <td>${portsHtml} ${esc(r.annotation?.purpose || r.detail)}</td>
            </tr>`;
          })
          .join("")}</tbody></table>`
      : '<div class="empty">No matching services</div>';
  } else if (currentView === "storage") {
    const diskMap = new Map((snapshot.topology?.nodes || []).filter((n) => n.nodeType === "disk").map((n) => [`${n.host}:${n.metrics?.mount}`, n]));
    html = rows.length
      ? `<div class="storage-grid">${rows
          .map((r, i) => {
            const topoDisk = diskMap.get(`${r.hostId}:${r.mount}`);
            const consumers = topoDisk?.consumers || [];
            const chips = consumers.slice(0, 5).map((c) => `<span class="badge">${esc(c.name)}</span>`).join("");
            return `<article class="disk-card" role="button" tabindex="0" data-detail="${i}">
              <div class="disk-top"><h3>${esc(topoDisk?.label || r.mount)}</h3><span class="pill ${r.percent >= 85 ? "warning" : "running"}">${r.percent}%</span></div>
              ${meterSvg(r.percent, r.percent >= 85 ? "warning" : "ok")}
              <div class="disk-bottom"><span>${humanBytes(r.used)} used</span><span>${humanBytes(r.available)} free · ${humanBytes(r.total)}</span></div>
              <div class="disk-device mono">${esc(r.host)} · ${esc(r.mount)} · ${esc(r.type)}</div>
              ${chips ? `<div class="topo-badges">${chips}${consumers.length > 5 ? `<span class="badge">+${consumers.length - 5}</span>` : ""}</div>` : ""}
            </article>`;
          })
          .join("")}</div>`
      : '<div class="empty">No filesystems</div>';
  } else if (currentView === "backups") {
    const schedules = rowsFor("schedules").filter((s) => showPlumbing || !s.plumbing);
    schedules.sort((a, b) => (a.next || Infinity) - (b.next || Infinity));
    const bkTable = rows.length
      ? `<table><thead><tr><th>Backup / Snapshot</th><th>Host</th><th>Status</th><th>Last Run</th><th>Storage</th><th>Detail</th></tr></thead><tbody>${rows
          .map(
            (r, i) => `<tr>
              <td class="name"><button class="name-button" data-detail="${i}">${esc(r.name)}</button></td>
              <td class="mono">${esc(r.host)}</td>
              <td>${pill(r.state)}</td>
              <td title="${esc(date(r.last))}">${esc(ago(r.last))}</td>
              <td>${humanBytes(r.storage?.bytes)}${r.storage?.label ? `<small>${esc(r.storage.label)}</small>` : ""}</td>
              <td>${esc(r.annotation?.purpose || r.detail)}</td>
            </tr>`,
          )
          .join("")}</tbody></table>`
      : '<div class="empty">No matching backups</div>';

    const schedHtml = schedules.length
      ? `<div class="inspector-section"><h3>Active Timers &amp; Cron (${schedules.length})</h3><table><thead><tr><th>Schedule</th><th>Host</th><th>Next</th><th>Last</th><th>Target</th></tr></thead><tbody>${schedules
          .map(
            (s) => `<tr>
              <td class="mono">${esc(s.name)}${s.schedule ? ` <span class="badge">${esc(s.schedule)}</span>` : ""}</td>
              <td class="mono">${esc(s.host)}</td>
              <td>${s.kind === "cron" ? "cron" : s.next ? esc(ago(s.next)) : "Unscheduled"}</td>
              <td>${esc(ago(s.last))}</td>
              <td class="mono">${esc(s.target)}</td>
            </tr>`,
          )
          .join("")}</tbody></table></div>`
      : "";
    html = bkTable + schedHtml;
  }

  $("inventory-content").innerHTML = html;
}

function _shortPort(p) {
  return ":" + String(p).split("->", 1)[0].split(":").pop();
}

function render() {
  if (!snapshot) return;
  renderNavigation();
  renderSidebarHosts();
  renderStatusRibbon();
  if (currentView === "topology") {
    renderTopology();
    renderAttention();
  } else {
    renderInventory();
  }
  const brand = snapshot.branding || {};
  brandName = brand.name || "Yagura";
  $("wordmark").textContent = brand.wordmark || brandName.toLowerCase();
  $("global-ask").hidden = !snapshot.ask?.enabled;
  $("mode").hidden = !snapshot.demo;
  $("mode").textContent = snapshot.demo ? "Demo" : "";
  document.title = `${brandName} · ${views[currentView][0]}`;
  renderedLastKnown = usingLastKnown();
  renderFreshness();
}

function renderFreshness() {
  if (!snapshot) {
    setText("connection-text", connectionLost ? "Disconnected" : "Connecting");
    $("connection-dot").className = "status-dot warning";
    return;
  }
  const allOnline = snapshot.hosts.length > 0 && snapshot.hosts.every((h) => h.online);
  const partial = snapshot.hosts.some((h) => h.warnings?.length);
  const stale = snapshotIsOld();
  $("connection-dot").className = "status-dot " + (allOnline && !partial && !stale && !connectionLost ? "" : "warning");
  setText(
    "connection-text",
    connectionLost ? "Disconnected" : stale ? "Stale" : snapshot.demo ? "Synthetic Demo" : !allOnline ? "Partial / Offline" : partial ? "Partial" : "Connected",
  );
  setText("last-updated", `${ago(snapshot.updatedAt)} · ${snapshot.refreshSeconds}s`);
}

function changeView(view) {
  if (!views[view]) return;
  currentView = view;
  $("page-title").textContent = views[view][1];
  $("view-topology").hidden = view !== "topology";
  $("view-inventory").hidden = view === "topology";
  render();
}

async function refresh() {
  if (fetching) return;
  fetching = true;
  $("refresh").disabled = true;
  try {
    const response = await fetch("/api/snapshot", { cache: "no-store", signal: AbortSignal.timeout(12000) });
    if (!response.ok) throw new Error("Server returned " + response.status);
    const next = await response.json();
    if (!Array.isArray(next.hosts)) throw new Error("Invalid snapshot");
    snapshot = next;
    connectionLost = false;
    const selected = $("host-filter").value;
    $("host-filter").innerHTML =
      '<option value="all">All hosts</option>' +
      snapshot.hosts.map((h) => `<option value="${esc(h.id)}">${esc(h.name)}</option>`).join("");
    if (snapshot.hosts.some((h) => h.id === selected)) $("host-filter").value = selected;
    $("error").hidden = true;
    render();
  } catch {
    connectionLost = true;
    $("error").hidden = false;
    setText("error", snapshot ? "Disconnected · Showing last known snapshot" : "Disconnected");
    renderFreshness();
  } finally {
    fetching = false;
    $("refresh").disabled = false;
  }
}

/* Inspector & Evidence & Ask */
function closeInspector() {
  resetAsk();
  detailRequest++;
  detailContext = null;
  currentSelection = null;
  selectedNodeId = null;
  $("inspector").hidden = true;
  renderTopology();
}

function detailsList(entries) {
  return `<dl class="diagnostic-grid">${entries
    .filter(([, v]) => v !== undefined && v !== null && v !== "")
    .map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(typeof v === "object" ? JSON.stringify(v) : v)}</dd>`)
    .join("")}</dl>`;
}

function plot(samples) {
  const values = samples.map((s) => s.load?.[0]).filter((n) => Number.isFinite(n));
  if (values.length < 2) return "";
  const max = Math.max(...values, 1);
  const points = values.map((n, i) => `${(i / (values.length - 1)) * 700},${65 - (n / max) * 55}`).join(" ");
  return `<svg class="sparkline" viewBox="0 0 700 72" preserveAspectRatio="none" role="img" aria-label="One-minute load history"><polyline points="${points}" fill="none" stroke="currentColor" stroke-width="2" vector-effect="non-scaling-stroke"/></svg><p class="host-chart-label">1m Load · ${esc(ago(samples[0].time))} — ${esc(ago(samples.at(-1).time))}</p>`;
}

async function openInspector(sel, initialTab = "summary") {
  resetAsk();
  detailContext = null;
  currentSelection = sel;
  const reqId = ++detailRequest;
  $("inspector").hidden = false;
  $("inspector-kind").textContent = sel.category === "stacks" ? (sel.scope || "stack") : sel.category;
  $("inspector-title").textContent = sel.label || sel.name || "Overview";
  $("inspector-sub").textContent = sel.host === "all" ? "Fleet-wide topology & state" : `${sel.host} · ${sel.scope || sel.category}`;
  $("inspector-body").innerHTML = '<div class="detail-loading" role="status">Loading…</div>';

  if (sel.category === "overview") {
    const sum = snapshot?.topology?.summary || {};
    const summaryHtml = detailsList([
      ["Hosts Online", `${sum.hostsOnline ?? 0} / ${sum.hostsTotal ?? 0}`],
      ["Active Stacks", `${sum.activeStacks ?? 0} (+${sum.dormantStacks ?? 0} dormant)`],
      ["Containers", `${sum.containersRunning ?? 0} / ${sum.containersTotal ?? 0} running`],
      ["Fabric Link", sum.linkSummary],
      ["Backups", `${sum.backupsHealthy ?? 0} / ${sum.backupsTotal ?? 0} healthy`],
      ["Alerts", String(sum.failedCount ?? 0)],
    ]);
    renderInspectorTabs(sel, summaryHtml, "", "", initialTab);
    return;
  }

  try {
    const query = new URLSearchParams({ host: sel.host, category: sel.category, name: sel.name, scope: sel.scope || "" });
    const response = await fetch("/api/detail?" + query, { signal: AbortSignal.timeout(25000), cache: "no-store" });
    if (!response.ok) throw new Error("Unavailable");
    const data = await response.json();
    if (reqId !== detailRequest) return;
    detailContext = data;
    const item = data.item;
    $("inspector-title").textContent = item.label || item.name || item.mount || item.id;
    $("inspector-sub").textContent = `${data.host || sel.host} · ${sel.category}`;

    let summaryHtml = "";
    if (sel.category === "stacks") {
      const entries = [
        ["Status", item.state],
        ["Host", data.host],
        ["Purpose", item.description || item.subtitle],
        ["Speed / MTU", item.metrics?.speed ? `${item.metrics.speed} Mbps · MTU ${item.metrics.mtu}` : null],
      ];
      summaryHtml += detailsList(entries);
      if (item.endpoints?.length) {
        summaryHtml += `<div class="inspector-section"><h3>Endpoints</h3><div class="chip-list">${item.endpoints
          .map((e) => `<span class="badge">${esc(typeof e === "string" ? e : `${e.hostName}:${e.interface} (${e.address || "—"}) · ${e.telemetry?.operstate || "?"}`)}</span>`)
          .join("")}</div></div>`;
      }
      if (item.members?.length) {
        summaryHtml += `<div class="inspector-section"><h3>Members (${item.members.length})</h3><div class="chip-list">${item.members
          .map(
            (m) =>
              `<button class="nav-chip" data-jump-host="${esc(m.host)}" data-jump-cat="services" data-jump-name="${esc(m.name)}" data-jump-scope="${esc(m.scope || "")}" data-jump-label="${esc(m.name)}">
                <span class="status-dot ${m.state === "failed" ? "failed" : m.state === "running" ? "" : "neutral"}"></span>
                <span>${esc(m.composeService || m.name)}</span>
              </button>`,
          )
          .join("")}</div></div>`;
      }
      const neighbors = data.diagnostics?.neighbors || [];
      if (neighbors.length) {
        summaryHtml += `<div class="inspector-section"><h3>Connected Nodes (${neighbors.length})</h3><div class="chip-list">${neighbors
          .map((nb) => {
            const ns = nb.node.selection || {};
            return `<button class="nav-chip" data-jump-node="${esc(nb.node.id)}" data-jump-host="${esc(ns.host || nb.node.host)}" data-jump-cat="${esc(ns.category || "stacks")}" data-jump-name="${esc(ns.name || nb.node.id)}" data-jump-scope="${esc(ns.scope || "")}" data-jump-label="${esc(nb.node.label)}">
              <span>${nb.direction === "in" ? "←" : "→"} ${esc(nb.node.label)}</span>
              ${nb.edge.label ? `<span class="badge">${esc(nb.edge.label)}</span>` : ""}
            </button>`;
          })
          .join("")}</div></div>`;
      }
    } else {
      const ann = item.annotation || {};
      const entries = [
        ["Host", data.host],
        ["Status", sel.category === "hosts" ? (item.online ? "online" : "offline") : sel.category === "disks" ? `${item.percent}% used` : item.state],
        ["Purpose", ann.purpose || item.description],
        ["Notes", ann.notes],
        ["Compose Project", item.project],
        ["Network Mode", item.networkMode],
        ["Networks", (item.networks || []).join(", ")],
        ["Ports", (item.ports || []).join(", ")],
        ["Result", item.result],
        ["Detail", item.detail],
        ["Mount", item.mount],
        ["Device", item.device],
        ["Storage", item.storage ? `${humanBytes(item.storage.bytes)} (${item.storage.label})` : null],
        ["Last", item.last ? date(item.last) : item.lastExit ? date(item.lastExit) : null],
        ["Collected", date(data.collectedAt)],
      ];
      summaryHtml += detailsList(entries);
      if (item.mounts?.length) {
        summaryHtml += `<div class="inspector-section"><h3>Mounts (${item.mounts.length})</h3><div class="chip-list">${item.mounts
          .map((m) => `<span class="badge">${esc(m.source)} → ${esc(m.destination)} (${m.rw ? "rw" : "ro"})</span>`)
          .join("")}</div></div>`;
      }
      if (sel.category === "disks") {
        const topoDisk = (snapshot.topology?.nodes || []).find((n) => n.nodeType === "disk" && n.host === sel.host && n.metrics?.mount === item.mount);
        if (topoDisk?.consumers?.length) {
          summaryHtml += `<div class="inspector-section"><h3>Consumers (${topoDisk.consumers.length})</h3><div class="chip-list">${topoDisk.consumers
            .map(
              (c) =>
                `<button class="nav-chip" data-jump-host="${esc(c.host)}" data-jump-cat="services" data-jump-name="${esc(c.name)}" data-jump-scope="${esc(c.scope || "")}" data-jump-label="${esc(c.name)}">${esc(c.name)} · ${esc(c.source)}</button>`,
            )
            .join("")}</div></div>`;
        }
      }
    }

    const fields = data.diagnostics?.fields || {};
    const fieldEntries = Object.entries(fields).map(([k, v]) => [
      k,
      /MemoryCurrent/.test(k) && Number(v) < 1e18 ? humanBytes(Number(v)) : k === "CPUUsageNSec" && Number(v) < 1e18 ? (Number(v) / 1e9).toFixed(2) + "s" : v,
    ]);
    const runtimeHtml =
      (data.diagnostics?.error ? `<p class="detail-error">${esc(data.diagnostics.error)}</p>` : "") +
      (fieldEntries.length ? detailsList(fieldEntries) : "") +
      plot(data.history?.samples || []) +
      ((data.history?.events || []).length
        ? `<div class="inspector-section"><h3>Transitions</h3>${data.history.events
            .map((e) => `<div class="event">${pill(e.state)} ${esc(e.result || "")}<div class="event-time">${esc(date(e.time))}</div></div>`)
            .join("")}</div>`
        : '<p class="section-note">No state transitions recorded yet.</p>');

    renderInspectorTabs(sel, summaryHtml, runtimeHtml, item.kind === "docker" || sel.category === "services" ? "pending" : "", initialTab);
  } catch {
    if (reqId === detailRequest) $("inspector-body").innerHTML = '<p class="detail-error">Details unavailable.</p>';
  }
}

function renderInspectorTabs(sel, summaryHtml, runtimeHtml, evidenceMode, initialTab) {
  const showEvidence = sel.category === "services";
  const showRuntime = sel.category !== "overview";
  const showAsk = Boolean(snapshot?.ask?.enabled);
  const tabs = [
    ["summary", "Summary"],
    ...(showEvidence ? [["evidence", "Logs & Source"]] : []),
    ...(showRuntime ? [["runtime", "Runtime & History"]] : []),
    ...(showAsk ? [["ask", "Ask"]] : []),
  ];

  const tabBtns = tabs
    .map(
      ([id, label]) =>
        `<button id="tab-${id}" role="tab" data-panel="${id}" aria-selected="${id === initialTab}" class="${id === initialTab ? "selected" : ""}">${esc(label)}</button>`,
    )
    .join("");

  $("inspector-body").innerHTML = `
    <div class="detail-tabs" role="tablist">${tabBtns}</div>
    <div id="panel-summary" data-detail-panel="summary" ${initialTab !== "summary" ? "hidden" : ""}>${summaryHtml}</div>
    ${showEvidence ? `<div id="panel-evidence" data-detail-panel="evidence" ${initialTab !== "evidence" ? "hidden" : ""}><div class="detail-loading">Open tab to load logs and compose/source excerpts…</div></div>` : ""}
    ${showRuntime ? `<div id="panel-runtime" data-detail-panel="runtime" ${initialTab !== "runtime" ? "hidden" : ""}>${runtimeHtml}</div>` : ""}
    ${showAsk ? `<div id="panel-ask" data-detail-panel="ask" ${initialTab !== "ask" ? "hidden" : ""}></div>` : ""}
  `;

  if (showAsk) mountAsk(sel);
  if (initialTab === "evidence" && showEvidence) loadEvidence(sel);
}

async function loadEvidence(sel, action = "context", path = "") {
  const panel = $("panel-evidence");
  if (!panel) return;
  panel.innerHTML = '<div class="detail-loading">Loading logs and source…</div>';
  try {
    const q = new URLSearchParams({ host: sel.host, category: "services", name: sel.name, scope: sel.scope || "", action });
    if (path) q.set("path", path);
    const resp = await fetch("/api/evidence?" + q, { signal: AbortSignal.timeout(20000), cache: "no-store" });
    if (!resp.ok) throw new Error("Unavailable");
    const data = await resp.json();
    const files = data.files || [];
    const selector = files.length
      ? `<div class="evidence-controls">
          <select id="evidence-file-select" class="evidence-select" aria-label="Select source file">
            <option value="">Context bundle (logs + entrypoints)</option>
            ${files.map((f) => `<option value="${esc(f)}" ${f === path ? "selected" : ""}>${esc(f)}</option>`).join("")}
          </select>
          <button id="evidence-logs-btn" class="button">Refresh Logs</button>
        </div>`
      : "";
    const blocks = (data.entries || [])
      .map((entry) => {
        const lines = (entry.lines || []).map((l) => `${String(l.number).padStart(4)}  ${l.text}`).join("\n");
        return `<div class="evidence-block">
          <div class="evidence-block-head"><span>${esc(entry.path)}</span><span>lines ${entry.startLine}–${entry.endLine}</span></div>
          <pre class="evidence-code"><code>${esc(lines)}</code></pre>
        </div>`;
      })
      .join("");
    const warns = (data.warnings || []).map((w) => `<p class="section-note">${esc(w)}</p>`).join("");
    panel.innerHTML = selector + (blocks || '<p class="detail-error">No log or source excerpts returned.</p>') + warns;

    if ($("evidence-file-select")) {
      $("evidence-file-select").addEventListener("change", (e) => {
        if (e.target.value) loadEvidence(sel, "read", e.target.value);
        else loadEvidence(sel, "context");
      });
    }
    if ($("evidence-logs-btn")) {
      $("evidence-logs-btn").addEventListener("click", () => loadEvidence(sel, "logs"));
    }
  } catch {
    panel.innerHTML = '<p class="detail-error">Evidence unavailable.</p>';
  }
}

function starterPromptsFor(sel) {
  if (sel.category === "overview") {
    return [
      "Summarize overall fleet health, 10GbE link status, and any backup risks.",
      "Which stacks depend on the NAS storage volumes?",
      "Where is data backed up off-site and locally?",
    ];
  }
  if (sel.category === "stacks") {
    return [
      "Explain how this stack's components, ports, and storage fit together.",
      "Are there any recent errors or unhealthy containers in this stack?",
      "What happens if the NAS or 10GbE link drops for this stack?",
    ];
  }
  if (sel.category === "disks") {
    return [
      "Which containers and backups write to this filesystem?",
      "Is this pool's current capacity or tier placement healthy?",
      "How is data on this volume backed up or snapshotted?",
    ];
  }
  return [
    "Explain what this container/service does, its networking, and storage mounts.",
    "Check recent logs and runtime state — is anything failing or misconfigured?",
    "How is its state backed up or protected?",
  ];
}

function resetAsk() {
  askState?.controller?.abort();
  askState = null;
}

function mountAsk(selection) {
  const panel = $("panel-ask");
  if (!panel) return;
  askState = {
    selection: { host: selection.host, category: selection.category, name: selection.name, scope: selection.scope || "" },
    conversation: crypto.randomUUID(),
    busy: false,
    controller: null,
  };
  const starters = starterPromptsFor(askState.selection)
    .map((p) => `<button type="button" class="ask-chip" data-ask-prompt="${esc(p)}">${esc(p)}</button>`)
    .join("");
  panel.innerHTML = `
    <div class="ask-starters">${starters}</div>
    <div id="ask-transcript" class="ask-transcript" role="log" aria-label="Ask conversation"></div>
    <form id="ask-form" class="ask-form">
      <textarea id="ask-question" rows="2" maxlength="2000" required placeholder="Ask about configuration, logs, mounts, networking, or health…" aria-label="Question"></textarea>
      <button id="ask-send" class="button button-accent" type="submit">Ask</button>
    </form>
  `;
  $("ask-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const msg = $("ask-question").value.trim();
    if (msg && !askState?.busy) {
      $("ask-question").value = "";
      submitAsk(msg);
    }
  });
  $("ask-question").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      if (!askState?.busy) $("ask-form").requestSubmit();
    }
  });
}

function renderSafeProse(container, text) {
  const blocks = String(text || "").split(/\n{2,}/);
  for (const block of blocks) {
    const lines = block.split("\n").filter((l) => l.trim().length > 0);
    if (lines.length && lines.every((l) => /^\s*[-*•]\s+/.test(l))) {
      const ul = document.createElement("ul");
      for (const l of lines) {
        const li = document.createElement("li");
        appendInlineCode(li, l.replace(/^\s*[-*•]\s+/, ""));
        ul.append(li);
      }
      container.append(ul);
    } else {
      const p = document.createElement("p");
      appendInlineCode(p, block);
      container.append(p);
    }
  }
}

function appendInlineCode(parent, text) {
  const parts = String(text).split(/(`[^`\n]+`)/g);
  for (const part of parts) {
    if (part.startsWith("`") && part.endsWith("`") && part.length >= 2) {
      const code = document.createElement("code");
      code.textContent = part.slice(1, -1);
      parent.append(code);
    } else {
      parent.append(document.createTextNode(part));
    }
  }
}

async function submitAsk(message) {
  const state = askState;
  if (!state || state.busy) return;
  state.busy = true;
  state.controller = new AbortController();
  $("ask-send").disabled = true;
  const transcript = $("ask-transcript");

  const qEl = document.createElement("p");
  qEl.className = "ask-question";
  qEl.textContent = message;
  transcript.append(qEl);

  const article = document.createElement("article");
  article.className = "ask-answer";
  const status = document.createElement("p");
  status.className = "section-note";
  status.textContent = "Inspecting telemetry, logs, and config…";
  article.append(status);
  transcript.append(article);
  article.scrollIntoView({ block: "nearest" });

  try {
    const resp = await fetch("/api/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Yagura-Ask": "1" },
      body: JSON.stringify({ selection: state.selection, message, conversation: state.conversation }),
      signal: AbortSignal.any([state.controller.signal, AbortSignal.timeout(135000)]),
    });
    const result = await resp.json();
    if (askState !== state) return;
    if (!resp.ok) throw new Error(result.error || "Ask unavailable");

    article.replaceChildren();
    const prose = document.createElement("div");
    prose.className = "ask-answer-body";
    renderSafeProse(prose, result.answer);
    article.append(prose);

    for (const [label, values] of [["Unknowns", result.unknowns], ["Next Checks", result.nextChecks]]) {
      if (!values?.length) continue;
      const h3 = document.createElement("h3");
      const ul = document.createElement("ul");
      h3.textContent = label;
      for (const v of values) {
        const li = document.createElement("li");
        appendInlineCode(li, v);
        ul.append(li);
      }
      article.append(h3, ul);
    }

    const sources = document.createElement("div");
    sources.className = "ask-sources";
    for (const src of result.sources || []) {
      if (src.excerpt?.lines?.length) {
        const details = document.createElement("details");
        details.className = "ask-evidence";
        const sum = document.createElement("summary");
        sum.className = "ask-source";
        sum.textContent = src.label;
        const pre = document.createElement("pre");
        const code = document.createElement("code");
        code.textContent = src.excerpt.lines.map((l) => `${l.number}  ${l.text}`).join("\n");
        pre.append(code);
        details.append(sum, pre);
        sources.append(details);
        continue;
      }
      const btn = document.createElement("button");
      btn.className = "ask-source";
      btn.type = "button";
      btn.textContent = src.label;
      btn.addEventListener("click", async () => {
        if (src.selection && src.selection.category !== "overview") {
          await openInspector(src.selection, src.view === "logs" || src.view === "source" ? "evidence" : src.view === "runtime" || src.view === "history" ? "runtime" : "summary");
        }
      });
      sources.append(btn);
    }
    const age = document.createElement("span");
    age.className = "section-note";
    age.textContent = [result.demo ? "Demo" : result.stale ? "Last known" : "", ago(result.collectedAt)].filter(Boolean).join(" · ");
    sources.append(age);
    article.append(sources);
  } catch (err) {
    if (askState !== state || err.name === "AbortError") return;
    article.replaceChildren();
    const errEl = document.createElement("p");
    errEl.className = "detail-error";
    errEl.textContent = err.name === "TimeoutError" ? "Request timed out" : err.message;
    article.append(errEl);
  } finally {
    if (askState === state) {
      state.busy = false;
      $("ask-send").disabled = false;
    }
  }
}

/* Events */
$("navigation").addEventListener("click", (e) => {
  const b = e.target.closest("[data-view]");
  if (b) changeView(b.dataset.view);
});

$("status-ribbon").addEventListener("click", (e) => {
  const b = e.target.closest("[data-ribbon-view]");
  if (b) changeView(b.dataset.ribbonView);
});

$("sidebar-hosts").addEventListener("click", (e) => {
  const b = e.target.closest("[data-host-inspect]");
  if (b) openInspector({ host: b.dataset.hostInspect, category: "hosts", name: b.dataset.hostInspect, scope: "", label: b.dataset.hostInspect });
});

$("global-ask").addEventListener("click", () => {
  openInspector({ host: "all", category: "overview", name: "overview", scope: "", label: "Fleet Overview" }, "ask");
});

$("refresh").addEventListener("click", refresh);
$("close-inspector").addEventListener("click", closeInspector);

$("topo-search").addEventListener("input", renderTopology);
$("edge-filter").addEventListener("click", (e) => {
  const b = e.target.closest("[data-edge-kind]");
  if (!b) return;
  edgeFilter = b.dataset.edgeKind;
  for (const btn of $("edge-filter").querySelectorAll("button")) btn.classList.toggle("selected", btn === b);
  renderTopology();
});
$("toggle-dormant").addEventListener("click", () => {
  showDormant = !showDormant;
  renderTopology();
});
$("topo-clear").addEventListener("click", () => {
  selectedNodeId = null;
  hoveredNodeId = null;
  edgeFilter = "all";
  $("topo-search").value = "";
  for (const btn of $("edge-filter").querySelectorAll("button")) btn.classList.toggle("selected", btn.dataset.edgeKind === "all");
  renderTopology();
});

$("topology-columns").addEventListener("click", (e) => {
  const memberBtn = e.target.closest("[data-member-name]");
  if (memberBtn) {
    e.stopPropagation();
    const card = memberBtn.closest("[data-node-id]");
    selectedNodeId = card ? card.dataset.nodeId : null;
    renderTopology();
    openInspector({
      host: memberBtn.dataset.memberHost,
      category: "services",
      name: memberBtn.dataset.memberName,
      scope: memberBtn.dataset.memberScope || "",
      label: memberBtn.dataset.memberName,
    });
    return;
  }
  const nodeEl = e.target.closest("[data-node-id]");
  if (!nodeEl) return;
  const node = (snapshot?.topology?.nodes || []).find((n) => n.id === nodeEl.dataset.nodeId);
  if (!node) return;
  selectedNodeId = node.id;
  renderTopology();
  openInspector({ ...node.selection, label: node.label });
});

$("topology-columns").addEventListener("pointerover", (e) => {
  const nodeEl = e.target.closest("[data-node-id]");
  const next = nodeEl ? nodeEl.dataset.nodeId : null;
  if (next !== hoveredNodeId) {
    hoveredNodeId = next;
    updateHighlightClasses();
  }
});
$("topology-columns").addEventListener("pointerleave", () => {
  if (hoveredNodeId) {
    hoveredNodeId = null;
    updateHighlightClasses();
  }
});

function updateHighlightClasses() {
  const focusId = hoveredNodeId || selectedNodeId;
  const neighborhood = computeNeighborhood(focusId);
  for (const el of $("topology-columns").querySelectorAll("[data-node-id]")) {
    const id = el.dataset.nodeId;
    const isSel = selectedNodeId === id;
    const isConn = Boolean(neighborhood && neighborhood.activeNodes.has(id) && !isSel);
    const isDim = Boolean(neighborhood && !neighborhood.activeNodes.has(id));
    el.classList.toggle("is-selected", isSel);
    el.classList.toggle("is-connected", isConn);
    el.classList.toggle("is-dimmed", isDim);
  }
  scheduleDrawEdges();
}

$("attention").addEventListener("click", (e) => {
  const row = e.target.closest("[data-detail-index]");
  if (!row) return;
  const item = attentionRows[Number(row.dataset.detailIndex)];
  if (!item) return;
  const obj = item[4];
  openInspector({ host: obj.hostId || obj.id, category: item[5], name: obj.name || obj.mount || obj.id, scope: obj.scope || "" });
});

for (const id of ["search", "host-filter", "status-filter"]) {
  $(id).addEventListener(id === "search" ? "input" : "change", renderInventory);
}
$("kind-filter").addEventListener("click", (e) => {
  const b = e.target.closest("[data-kind]");
  if (!b) return;
  kindFilter = b.dataset.kind;
  for (const btn of $("kind-filter").querySelectorAll("button")) btn.classList.toggle("selected", btn === b);
  renderInventory();
});
$("toggle-plumbing").addEventListener("click", () => {
  showPlumbing = !showPlumbing;
  renderNavigation();
  renderInventory();
});

$("fabric-cards").addEventListener("click", (e) => {
  const card = e.target.closest("[data-fabric-id]");
  if (!card) return;
  const node = (snapshot?.topology?.nodes || []).find((n) => n.id === card.dataset.fabricId);
  if (node) openInspector({ ...node.selection, label: node.label });
});

$("inventory-content").addEventListener("click", (e) => {
  const b = e.target.closest("[data-detail]");
  if (!b) return;
  const r = visibleRows[Number(b.dataset.detail)];
  if (r) openInspector({ host: r.hostId, category: r.category, name: r.name || r.mount, scope: r.scope || "", label: r.name || r.mount });
});

$("inspector-body").addEventListener("click", (e) => {
  const tab = e.target.closest("[data-panel]");
  if (tab) {
    const panelName = tab.dataset.panel;
    for (const t of $("inspector-body").querySelectorAll("[data-panel]")) {
      const sel = t === tab;
      t.classList.toggle("selected", sel);
      t.setAttribute("aria-selected", String(sel));
    }
    for (const p of $("inspector-body").querySelectorAll("[data-detail-panel]")) {
      p.hidden = p.dataset.detailPanel !== panelName;
    }
    if (panelName === "evidence" && currentSelection) loadEvidence(currentSelection);
    if (panelName === "ask" && $("ask-question")) $("ask-question").focus();
    return;
  }

  const starter = e.target.closest("[data-ask-prompt]");
  if (starter && !askState?.busy) {
    submitAsk(starter.dataset.askPrompt);
    return;
  }

  const jump = e.target.closest("[data-jump-name]");
  if (jump) {
    if (jump.dataset.jumpNode) {
      selectedNodeId = jump.dataset.jumpNode;
      renderTopology();
    }
    openInspector({
      host: jump.dataset.jumpHost,
      category: jump.dataset.jumpCat,
      name: jump.dataset.jumpName,
      scope: jump.dataset.jumpScope || "",
      label: jump.dataset.jumpLabel || jump.dataset.jumpName,
    });
  }
});

document.addEventListener("keydown", (e) => {
  const activeTag = document.activeElement?.tagName;
  if (e.key === "/" && activeTag !== "INPUT" && activeTag !== "TEXTAREA") {
    e.preventDefault();
    const target = currentView === "topology" ? $("topo-search") : $("search");
    target?.focus();
  } else if (e.key === "Escape" && !$("inspector").hidden) {
    closeInspector();
  }
});

if (typeof ResizeObserver !== "undefined") {
  new ResizeObserver(scheduleDrawEdges).observe($("topology-columns"));
}
window.addEventListener("resize", scheduleDrawEdges);

renderNavigation();
refresh();
setInterval(refresh, 30000);
setInterval(() => {
  if (snapshot && usingLastKnown() !== renderedLastKnown) render();
  else renderFreshness();
}, 10000);
