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
  triage: '<path d="M6 16v-5a6 6 0 0 1 12 0v5l2 2H4l2-2Z"/><path d="M10 21h4"/>',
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
$("search-icon").innerHTML = icon("search");
$("topo-search-icon").innerHTML = icon("search");

const views = {
  triage: ["Triage", "Triage"],
  topology: ["Topology", "Infrastructure Map"],
  services: ["Services", "Stacks & Services"],
  storage: ["Storage", "Storage & Fabric"],
  backups: ["Backups", "Backups & Schedules"],
};

let currentView = "triage";
let snapshot = null;
let kindFilter = "all";
let showPlumbing = false;
let showDormant = false;
let edgeFilter = "all";
let selectedNodeId = null;
let hoveredNodeId = null;
let visibleRows = [];
let fetching = false;
let brandName = "Yagura";
let detailRequest = 0;
let connectionLost = false;
let renderedLastKnown = false;
let detailContext = null;
let currentSelection = null;
let drawFrame = 0;
let changes; // undefined while loading, null when /api/changes does not answer
let showAllChanges = false;
let agentSwitch = { busy: false, note: "" };
// Request id -> the owner's click on it and what came of it, kept while the triage view stays open.
const decisions = new Map();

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

function pendingApprovals() {
  return (snapshot?.agents?.pending || []).filter((r) => !decisions.get(r.id)?.settled);
}

function renderNavigation() {
  const topo = snapshot?.topology || {};
  const counts = snapshot
    ? {
        triage: pendingApprovals().length || undefined,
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
          ${counts[key] === undefined ? "" : key === "triage" ? `<span class="nav-number nav-pending">${counts[key]}<span class="sr-only"> waiting for approval</span></span>` : `<span class="nav-number">${counts[key]}</span>`}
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
  const pools = snapshot.hosts.reduce(
    (n, h) => n + h.disks.filter((d) => !["/boot", "/boot/efi", "/overlay", "/mnt/factory"].includes(d.mount) || d.percent >= 85).length,
    0,
  );
  const failedCount = snapshot.issues.length;
  const cards = [
    ["Hosts", `${s.hostsOnline ?? 0}<span>/ ${s.hostsTotal ?? 0}</span>`, hostsOk ? "All online" : "Check connectivity", "host", hostsOk ? "positive" : "warning-text", "topology"],
    ["Stacks & Containers", `${s.containersRunning ?? 0}<span>/ ${s.containersTotal ?? 0}</span>`, `${s.activeStacks ?? 0} active · ${s.dormantStacks ?? 0} dormant`, "docker", "positive", "services"],
    ["10GbE Fabric", s.linkState === "running" ? "UP" : (s.linkState || "—").toUpperCase(), s.linkSummary || "Direct storage", "link", linkCls, "storage"],
    ["Storage Pools", `${pools - storageAlerts}<span>/ ${pools}</span>`, storageAlerts ? `${storageAlerts} disk ≥85%` : "All pools healthy", "storage", storageAlerts ? "warning-text" : "positive", "storage"],
    ["Backups & Alerts", `${s.backupsHealthy ?? 0}<span>/ ${s.backupsTotal ?? 0}</span>`, failedCount ? `${failedCount} open issue${failedCount > 1 ? "s" : ""}` : "No open issues", "backups", failedCount ? "danger-text" : "positive", "backups"],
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
                .map((b) => `<span class="badge ${esc(b.kind)}">${b.kind === "port" ? linkWords(n, b.label) : esc(b.label)}</span>`)
                .join("")}</div>`
            : "";

          return `<article class="${classes}" tabindex="0" role="button" data-node-id="${esc(n.id)}" aria-label="${esc(n.label)}">
            <div class="topo-node-top">
              <div>
                <div class="topo-node-title">${esc(n.label)}</div>
                <div class="topo-node-sub">${n.nodeType === "ingress" ? linkWords(n, n.subtitle) : esc(n.subtitle)}</div>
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

const rendered = {};
// Writing the same markup again on every refresh would drop focus, a text selection or a tap in progress.
function setHtml(id, html) {
  if (rendered[id] === html) return;
  rendered[id] = html;
  $(id).innerHTML = html;
}

const openAttrs = (sel) =>
  `data-open-host="${esc(sel.host)}" data-open-category="${esc(sel.category)}" data-open-name="${esc(sel.name)}" data-open-scope="${esc(sel.scope || "")}"`;

// One line of a triage list that opens the inspector. Every argument but sel is escaped HTML.
const triageRow = (sel, lead, title, detail, aside) =>
  `<button class="attention-row" ${openAttrs(sel)}>${lead}<span class="attention-copy"><strong>${title}</strong>${detail ? `<span>${detail}</span>` : ""}</span> <span class="attention-host">${aside}</span></button>`;

function renderApprovals() {
  const pending = snapshot.agents?.pending || [];
  // A decided request stays, with its result, after the snapshot has dropped it, until it would have expired.
  for (const [id, decision] of decisions) {
    const expires = timeValue(decision.request.expiresAt);
    if (!decision.busy && expires && expires < Date.now()) decisions.delete(id);
  }
  const decided = [...decisions.values()].map((d) => d.request).filter((r) => !pending.some((p) => p.id === r.id));
  const requests = [...pending, ...decided];
  $("approvals").hidden = currentView !== "triage" || !requests.length;
  const waiting = pendingApprovals().length;
  setHtml(
    "approvals",
    `<div class="section-heading"><h2>${waiting ? "Waiting for your approval" : "Agent requests"} <span class="count">${waiting || ""}</span></h2></div>
    <div class="approval-list">${requests
      .map((r) => {
        const decision = decisions.get(r.id);
        const sel = r.selection || {};
        const host = snapshot.hosts.find((h) => h.id === sel.host);
        const left = ((timeValue(r.expiresAt)?.getTime() ?? NaN) - Date.now()) / 1000;
        const expiry = left <= 0 ? "expired" : left < 60 ? "expires in under a minute" : left ? `expires ${ago(r.expiresAt)}` : "";
        // The server decides whether a request can still be answered; this clock only labels it.
        const buttons = pending.includes(r) && !decision?.settled;
        return `<article class="approval">
          <div class="approval-copy">
            <h3>${esc(r.agent)} asks to ${esc(r.verb)} <button class="name-button" ${openAttrs({ ...sel, category: "services" })}>${esc(sel.name)}</button></h3>
            <p class="section-note">${esc([host?.name || sel.host, r.action, `asked ${ago(r.requestedAt)}`, expiry].filter(Boolean).join(" · "))}</p>
            <blockquote class="approval-reason"><span class="section-note">Reason given by ${esc(r.agent)}</span>${esc(r.reason)}</blockquote>
            ${decision ? `<p class="${decision.failed ? "detail-error" : "section-note"}" role="status">${esc(decision.text)}</p>` : ""}
          </div>
          ${
            buttons
              ? `<div class="approval-actions">${[["true", "Approve", "button button-accent"], ["false", "Deny", "button"]]
                  .map(([approve, label, cls]) => `<button class="${cls}" data-approval="${esc(r.id)}" data-approve="${approve}" ${decision?.busy ? "disabled" : ""}>${label}</button>`)
                  .join("")}</div>`
              : ""
          }
        </article>`;
      })
      .join("")}</div>`,
  );
}

async function decide(id, approve) {
  const request = (snapshot.agents?.pending || []).find((r) => r.id === id);
  if (!request || decisions.get(id)?.busy) return;
  const decision = { request, busy: true, text: approve ? "Approving…" : "Denying…" };
  decisions.set(id, decision);
  renderApprovals();
  try {
    const response = await fetch("/api/approval", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Yagura-Action": "1" },
      body: JSON.stringify({ id, approve }),
      signal: AbortSignal.timeout(130000),
    });
    const result = await response.json();
    decision.settled = response.ok && result.ok === true;
    decision.text = !response.ok
      ? result.error || "Server returned " + response.status
      : [decision.settled ? (approve ? "Approved" : "Denied") : `${approve ? "Approve" : "Deny"} failed`, result.detail].filter(Boolean).join(": ");
  } catch {
    decision.text = "The dashboard did not answer";
  }
  decision.busy = false;
  decision.failed = !decision.settled;
  render();
  refresh();
}

function renderAttention() {
  const issues = snapshot.issues;
  $("attention-section").hidden = !issues.length;
  $("attention-count").textContent = String(issues.length);
  setHtml(
    "attention",
    issues
      .map((issue) =>
        triageRow(
          issue.selection,
          `<span class="attention-symbol ${esc(issue.level)}" aria-hidden="true">!</span>`,
          esc(issue.title),
          esc([issue.detail, "opened " + ago(issue.since)].filter(Boolean).join(" · ")),
          `${esc(issue.hostName)} ↗`,
        ),
      )
      .join(""),
  );
}

function renderAgentSwitch() {
  const paused = Boolean(snapshot.agents?.paused);
  setHtml(
    "agent-switch",
    `<div class="attention-copy">
      <strong>Agent actions ${pill(paused ? "warning" : "running", paused ? "Paused" : "Allowed")}</strong>
      <span>${paused ? "Every action an agent asks for is refused until you switch this off." : "Agents can run the actions the allowlist gives them, or ask you for approval."}</span>
      ${agentSwitch.note ? `<p class="detail-error" role="status">${esc(agentSwitch.note)}</p>` : ""}
    </div>
    <button id="pause-agents" class="button button-toggle" aria-pressed="${paused}" ${agentSwitch.busy ? "disabled" : ""}>Pause agent actions</button>`,
  );
}

async function pauseAgents(paused) {
  agentSwitch = { busy: true, note: "" };
  renderAgentSwitch();
  let note = "";
  try {
    const response = await fetch("/api/agents", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Yagura-Action": "1" },
      body: JSON.stringify({ paused }),
      signal: AbortSignal.timeout(12000),
    });
    const result = await response.json();
    if (response.ok) snapshot.agents = { ...snapshot.agents, paused: result.paused };
    else note = `Not changed: ${result.error || "server returned " + response.status}`;
  } catch {
    note = "Not changed: the dashboard did not answer";
  }
  agentSwitch = { busy: false, note };
  renderAgentSwitch();
}

async function loadChanges() {
  try {
    const response = await fetch("/api/changes?hours=24", { cache: "no-store", signal: AbortSignal.timeout(12000) });
    if (!response.ok) throw new Error("Server returned " + response.status);
    const data = await response.json();
    if (!Array.isArray(data.events)) throw new Error("Invalid changes");
    changes = data.events;
  } catch {
    changes = null;
  }
  if (snapshot && currentView === "triage") renderChanges();
}

function renderChanges() {
  $("changes-count").textContent = changes ? String(changes.length) : "";
  if (!changes?.length) {
    setHtml(
      "changes",
      changes === null
        ? '<p class="detail-error">Changes are unavailable.</p>'
        : `<p class="section-note">${changes ? "Nothing changed." : "Loading…"}</p>`,
    );
    return;
  }
  const shown = showAllChanges ? changes : changes.slice(0, 12);
  setHtml(
    "changes",
    `<div class="attention-list">${shown
      .map((e) => {
        const tone = { online: "running", offline: "failed" }[e.state];
        return triageRow(
          e,
          "",
          `${esc(e.category === "hosts" ? e.hostName || e.name : e.name)} ${pill(tone || e.state, tone && e.state)}`,
          esc(e.detail || ""),
          `<span title="${esc(date(e.time))}">${esc(e.hostName || e.host)} · ${esc(ago(e.time))}</span>`,
        );
      })
      .join("")}</div>${
      shown.length < changes.length ? `<button id="changes-more" class="button button-ghost">Show all ${changes.length}</button>` : ""
    }`,
  );
}

function renderTriageBackups() {
  const order = { failed: 0, stale: 1, unknown: 2 };
  const rows = snapshot.hosts
    .flatMap((h) => h.backups.filter((b) => !b.plumbing || b.state === "failed").map((b) => ({ backup: b, host: h })))
    .sort((a, b) => (order[a.backup.state] ?? 3) - (order[b.backup.state] ?? 3));
  $("backups-count").textContent = String(rows.length);
  const list = rows
    .map(({ backup: b, host }) => {
      // A marker file is written on success. A unit reports its last exit, a success only while it is "completed".
      const last = !timeValue(b.last)
        ? "no run recorded"
        : `${b.scope === "artifact" || b.state === "completed" ? "succeeded" : "last ran"} ${ago(b.last)}`;
      const next = timeValue(host.schedules.find((s) => s.target === b.name && s.scope === b.scope)?.next);
      return triageRow(
        { host: host.id, category: "backups", name: b.name, scope: b.scope },
        "",
        `${esc(b.name)} ${pill(b.state)}`,
        "",
        `<span title="${esc(date(b.last))}">${esc([host.name, last, next > Date.now() ? `next ${ago(next)}` : ""].filter(Boolean).join(" · "))}</span>`,
      );
    })
    .join("");
  setHtml("triage-backups", list ? `<div class="attention-list">${list}</div>` : '<p class="section-note">No backups are tracked.</p>');
}

function renderTriage() {
  renderAttention();
  // An empty issue list says nothing while the snapshot is stale or was never collected.
  $("triage-clear").hidden = snapshot.issues.length > 0 || !$("approvals").hidden || usingLastKnown();
  renderAgentSwitch();
  renderChanges();
  renderTriageBackups();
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
  if (!snapshot || currentView === "triage" || currentView === "topology") return;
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
            const portsHtml = (r.ports || []).slice(0, 2).map((p) => `<span class="badge port">${linked(portUrl(r.hostId, p), esc(_shortPort(p)))}</span>`).join(" ");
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

const linked = (url, html) =>
  url ? `<a class="ext" href="${esc(url)}" target="_blank" rel="noopener noreferrer">${html}</a>` : html;

// The snapshot has no address for a host. The one this browser is known to reach is the name the
// dashboard was loaded from, when that is the host's own name.
function hostAddress(hostId) {
  const name = String(snapshot.hosts.find((h) => h.id === hostId)?.hostname || "").toLowerCase();
  const page = location.hostname.toLowerCase();
  return name && (page === name || page.startsWith(name + ".")) ? location.hostname : null;
}

// A published port reads "8080->80/tcp", "127.0.0.1:9000->9000/tcp" or "tailnet:8080->80/tcp".
// Loopback and other single-address binds get no link; a tailnet bind only when loaded over the tailnet.
function portUrl(hostId, port) {
  const bind = /^(?:(.*):)?(\d+)->\d+\/tcp$/.exec(port);
  const address = hostAddress(hostId);
  if (!bind || !address || (bind[1] && !(bind[1] === "tailnet" && address.endsWith(".ts.net")))) return null;
  return `http://${address}:${bind[2]}/`;
}

// A ":8096" label has lost how the port is bound, so look the port up among the host's containers.
function publishedUrl(hostId, label) {
  const host = snapshot.hosts.find((h) => h.id === hostId);
  for (const service of host?.services || []) {
    for (const port of service.ports || []) if (_shortPort(port) === label) return portUrl(hostId, port);
  }
  return null;
}

const DOMAIN = /^(?:[a-z0-9-]+\.)+[a-z]{2,}$/i;

// Port badges and ingress endpoints are short free text. An ingress's text is the owner's own, such
// as ":8443 -> app (127.0.0.1:8080)" or "app.example.org -> proxy". A word that is a domain name
// links to it over https. A ":port" word links to that port under the ingress's domain when its
// subtitle is one, and otherwise to the port as a container publishes it on the node's host.
function linkWords(node, text) {
  const domain = node.nodeType === "ingress" && DOMAIN.test(node.subtitle) ? node.subtitle : null;
  const words = String(text ?? "")
    .split(/(\s+)/)
    .map((word) => {
      const url = DOMAIN.test(word)
        ? `https://${word}/`
        : !/^:\d+$/.test(word)
          ? null
          : domain
            ? `https://${domain}${word}/`
            : publishedUrl(node.host, word);
      return linked(url, esc(word));
    });
  // One element, so that a badge, which lays its children out in a row, wraps the text as text.
  return `<span>${words.join("")}</span>`;
}

function render() {
  if (!snapshot) return;
  renderNavigation();
  renderSidebarHosts();
  renderStatusRibbon();
  renderApprovals();
  if (currentView === "triage") renderTriage();
  else if (currentView === "topology") renderTopology();
  else renderInventory();
  const brand = snapshot.branding || {};
  brandName = brand.name || "Yagura";
  $("wordmark").textContent = brand.wordmark || brandName.toLowerCase();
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
  if (view !== "triage") {
    for (const [id, decision] of decisions) if (!decision.busy) decisions.delete(id);
  }
  currentView = view;
  $("page-title").textContent = views[view][1];
  $("view-triage").hidden = view !== "triage";
  $("view-topology").hidden = view !== "topology";
  $("view-inventory").hidden = view === "triage" || view === "topology";
  render();
  if (view === "triage") loadChanges();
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
    if (currentView === "triage") loadChanges();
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

/* Inspector & Evidence */
function closeInspector() {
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
  detailContext = null;
  currentSelection = sel;
  const reqId = ++detailRequest;
  $("inspector").hidden = false;
  $("inspector-kind").textContent = sel.category === "stacks" ? (sel.scope || "stack") : sel.category;
  $("inspector-title").textContent = sel.label || sel.name;
  $("inspector-sub").textContent = `${sel.host} · ${sel.scope || sel.category}`;
  $("inspector-body").innerHTML = '<div class="detail-loading" role="status">Loading…</div>';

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
          .map((e) => `<span class="badge">${typeof e === "string" ? linkWords(item, e) : esc(`${e.hostName}:${e.interface} (${e.address || "—"}) · ${e.telemetry?.operstate || "?"}`)}</span>`)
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
        ["Result", item.result],
        ["Detail", item.detail],
        ["Mount", item.mount],
        ["Device", item.device],
        ["Storage", item.storage ? `${humanBytes(item.storage.bytes)} (${item.storage.label})` : null],
        ["Last", item.last ? date(item.last) : item.lastExit ? date(item.lastExit) : null],
        ["Collected", date(data.collectedAt)],
      ];
      if (item.actions?.length) {
        summaryHtml += `<div class="inspector-section"><h3>Actions</h3><div class="chip-list">${item.actions
          .map((verb) => `<button class="button" data-action-verb="${esc(verb)}">${esc(verb[0].toUpperCase() + verb.slice(1))}</button>`)
          .join("")}</div><p id="action-result" class="section-note" role="status"></p></div>`;
      }
      summaryHtml += detailsList(entries);
      if (item.ports?.length) {
        summaryHtml += `<div class="inspector-section"><h3>Published Ports</h3><div class="chip-list">${item.ports
          .map((p) => `<span class="badge">${linked(portUrl(sel.host, p), esc(p))}</span>`)
          .join("")}</div></div>`;
      }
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

async function runAction(sel, verb) {
  if (!confirm(`${verb[0].toUpperCase() + verb.slice(1)} ${sel.name}?`)) return;
  for (const button of $("inspector-body").querySelectorAll("[data-action-verb]")) button.disabled = true;
  $("action-result").textContent = `${verb} in progress…`;
  let text;
  try {
    const response = await fetch("/api/action", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Yagura-Action": "1" },
      body: JSON.stringify({ selection: { host: sel.host, name: sel.name, scope: sel.scope }, verb }),
      signal: AbortSignal.timeout(130000),
    });
    const result = await response.json();
    text = !response.ok ? result.error : result.ok ? `${verb} succeeded` : `${verb} failed: ${result.detail}`;
  } catch {
    text = "The dashboard did not answer";
  }
  // The server collects again right after an action; give it a moment before redrawing.
  await new Promise((resolve) => setTimeout(resolve, 4000));
  await refresh();
  if (currentSelection !== sel) return;
  await openInspector(sel);
  if ($("action-result")) $("action-result").textContent = text;
}

function renderInspectorTabs(sel, summaryHtml, runtimeHtml, evidenceMode, initialTab) {
  const showEvidence = sel.category === "services";
  const tabs = [
    ["summary", "Summary"],
    ...(showEvidence ? [["evidence", "Logs & Source"]] : []),
    ["runtime", "Runtime & History"],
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
    <div id="panel-runtime" data-detail-panel="runtime" ${initialTab !== "runtime" ? "hidden" : ""}>${runtimeHtml}</div>
  `;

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
  if (e.target.closest("a")) return;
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

for (const id of ["approvals", "view-triage"]) {
  $(id).addEventListener("click", (e) => {
    const open = e.target.closest("[data-open-name]")?.dataset;
    const approval = e.target.closest("[data-approval]")?.dataset;
    if (open) openInspector({ host: open.openHost, category: open.openCategory, name: open.openName, scope: open.openScope, label: open.openName });
    else if (approval) decide(approval.approval, approval.approve === "true");
    else if (e.target.closest("#pause-agents")) pauseAgents(!snapshot.agents?.paused);
    else if (e.target.closest("#changes-more")) {
      showAllChanges = true;
      renderChanges();
    }
  });
}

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
    return;
  }

  const action = e.target.closest("[data-action-verb]");
  if (action && currentSelection) {
    runAction(currentSelection, action.dataset.actionVerb);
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
