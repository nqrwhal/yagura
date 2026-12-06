"""Pure, config-driven infrastructure topology builder across four lanes.

Turns raw host telemetry, container metadata, network links, storage mounts,
and backup state into a unified graph suitable for interactive UI rendering
and grounded Ask context. Contains no deployment-specific names or paths.
"""


def _service_key(host_id, s):
    return (host_id, s.get("name", ""), s.get("scope", ""))


def _agg_state(states, allow_dormant=False):
    if not states:
        return "stopped" if allow_dormant else "unknown"
    if any(s == "failed" for s in states):
        return "failed"
    if any(s == "stale" for s in states):
        return "warning"
    running = sum(1 for s in states if s in ("running", "completed"))
    if running == len(states):
        return "running"
    if running > 0:
        return "warning"
    return "stopped" if allow_dormant else "stopped"


def _fmt_speed(speed):
    if not isinstance(speed, (int, float)) or speed <= 0:
        return None
    if speed >= 1000:
        gbps = speed / 1000.0
        return f"{int(gbps) if gbps.is_integer() else round(gbps, 1)} Gbps"
    return f"{int(speed)} Mbps"


def _clean_port_label(p):
    # e.g. "127.0.0.1:8769->8768/tcp" -> ":8769" (loopback), "2283->2283/tcp" -> ":2283"
    left = str(p).split("->", 1)[0]
    if ":" in left:
        prefix, port = left.rsplit(":", 1)
        return f"{prefix}:{port}" if prefix == "tailnet" else f":{port}"
    return f":{left}"


def build_topology(hosts, config_topology=None):
    cfg = config_topology or {}
    host_by_id = {h["id"]: h for h in hosts}
    claimed = set()
    nodes = []
    edges = []
    edge_keys = set()

    def add_edge(src, dst, kind, label="", state="running"):
        if not src or not dst or src == dst:
            return
        k = (src, dst, kind)
        if k in edge_keys:
            return
        edge_keys.add(k)
        edges.append({
            "id": f"e:{len(edges) + 1}",
            "from": src,
            "to": dst,
            "kind": kind,
            "label": label,
            "state": state,
        })

    # --- 1. Compute Stacks ---
    stack_nodes = []
    stack_by_id = {}
    service_to_stack = {}

    def make_stack_node(spec, host, matched_services):
        running = sum(1 for s in matched_services if s.get("state") in ("running", "completed"))
        failed = sum(1 for s in matched_services if s.get("state") == "failed")
        total = len(matched_services)
        cfg_dormant = bool(spec.get("dormant"))
        is_dormant = (cfg_dormant or (running == 0 and total > 0)) and failed == 0
        state = _agg_state([s.get("state") for s in matched_services], allow_dormant=is_dormant)

        ports = []
        seen_ports = set()
        vpn_parents = []
        members = []
        for s in matched_services:
            for p in s.get("ports") or []:
                lbl = _clean_port_label(p)
                if lbl not in seen_ports:
                    seen_ports.add(lbl)
                    ports.append(lbl)
            nm = s.get("networkMode") or ""
            if nm.startswith("container:"):
                parent = nm.split(":", 1)[1]
                if parent not in vpn_parents:
                    vpn_parents.append(parent)
            members.append({
                "host": host["id"],
                "name": s["name"],
                "kind": s.get("kind", "systemd"),
                "scope": s.get("scope", ""),
                "state": s.get("state", "unknown"),
                "health": s.get("health"),
                "detail": s.get("detail", ""),
                "description": s.get("description", ""),
                "project": s.get("project", ""),
                "composeService": s.get("composeService", ""),
                "ports": s.get("ports") or [],
                "networks": s.get("networks") or [],
                "networkMode": nm,
                "mounts": s.get("mounts") or [],
                "annotation": s.get("annotation") or {},
            })

        badges = []
        if total:
            badges.append({"label": f"{running}/{total} up" if not failed else f"{failed} failed", "kind": state})
        for p in ports[:3]:
            badges.append({"label": p, "kind": "port"})
        if len(ports) > 3:
            badges.append({"label": f"+{len(ports) - 3} ports", "kind": "muted"})
        for parent in vpn_parents[:1]:
            badges.append({"label": f"net:{parent}", "kind": "network"})

        node_id = spec["id"]
        subtitle = spec.get("subtitle") or f"{host.get('name', host['id'])} · {running}/{total} active"
        node = {
            "id": node_id,
            "lane": "compute",
            "nodeType": "stack",
            "host": host["id"],
            "hostName": host.get("name", host["id"]),
            "label": spec["label"],
            "subtitle": subtitle,
            "category": spec.get("category", "stack"),
            "description": spec.get("description", ""),
            "state": state,
            "dormant": is_dormant,
            "badges": badges,
            "metrics": {
                "runningCount": running,
                "failedCount": failed,
                "totalCount": total,
                "ports": ports,
            },
            "members": members,
            "selection": {"host": host["id"], "category": "stacks", "name": node_id, "scope": "stack"},
        }
        for s in matched_services:
            service_to_stack[_service_key(host["id"], s)] = node_id
        stack_nodes.append(node)
        stack_by_id[node_id] = node
        return node

    for spec in cfg.get("stacks", []):
        hid = spec.get("host") or (hosts[0]["id"] if hosts else "compute")
        host = host_by_id.get(hid)
        if not host:
            continue
        projects = set(spec.get("projects") or [])
        names = set(spec.get("services") or [])
        prefixes = tuple(spec.get("prefixes") or [])
        matched = []
        for s in host.get("services", []):
            sk = _service_key(hid, s)
            if sk in claimed:
                continue
            if (s.get("project") in projects
                    or s.get("name") in names
                    or (prefixes and s.get("name", "").startswith(prefixes))):
                matched.append(s)
                claimed.add(sk)
        if matched or spec.get("showEmpty"):
            make_stack_node(spec, host, matched)

    # Auto-group unclaimed Docker containers by compose project or container name.
    backup_names = set()
    for h in hosts:
        for b in h.get("backups", []):
            backup_names.add((h["id"], b.get("name", ""), b.get("scope", "")))

    for h in hosts:
        hid = h["id"]
        by_project = {}
        host_services = []
        for s in h.get("services", []):
            sk = _service_key(hid, s)
            if sk in claimed:
                continue
            if s.get("kind") == "docker":
                key = s.get("project") or s.get("name")
                by_project.setdefault(key, []).append(s)
                claimed.add(sk)
            elif not s.get("plumbing") and sk not in backup_names:
                host_services.append(s)
                claimed.add(sk)
        for proj, members in sorted(by_project.items()):
            make_stack_node({
                "id": f"stack:{hid}:{proj}",
                "host": hid,
                "label": proj,
                "category": "docker",
                "description": members[0].get("annotation", {}).get("purpose", ""),
            }, h, members)
        failed_unclaimed = [s for s in host_services if s.get("state") == "failed"]
        if failed_unclaimed or (host_services and not cfg.get("stacks")):
            target_svcs = host_services if not cfg.get("stacks") else failed_unclaimed
            make_stack_node({
                "id": f"stack:{hid}:host-services",
                "host": hid,
                "label": f"{h.get('name', hid)} " + ("Unclaimed Failures" if cfg.get("stacks") else "Host Daemons"),
                "category": "host",
                "description": "Unclaimed systemd services on " + h.get("name", hid),
            }, h, target_svcs)

    nodes.extend(stack_nodes)

    # Configured stack-to-stack dependency edges (plus intra-stack container:X labels already visible)
    for spec in cfg.get("stacks", []):
        sid = spec["id"]
        if sid not in stack_by_id:
            continue
        for dep in spec.get("dependsOn", []):
            if isinstance(dep, dict):
                to_id, lbl = dep.get("target"), dep.get("label", "depends")
            else:
                to_id, lbl = dep, "depends"
            if to_id in stack_by_id:
                add_edge(sid, to_id, "network", lbl, stack_by_id[to_id]["state"])

    # --- 2. Ingress Lane ---
    ingress_specs = cfg.get("ingress", [])
    if ingress_specs:
        for spec in ingress_specs:
            targets = [t for t in spec.get("targets", []) if t in stack_by_id or host_by_id.get(t)]
            target_states = [stack_by_id[t]["state"] for t in targets if t in stack_by_id]
            state = _agg_state(target_states, allow_dormant=True)
            if spec.get("dormant"):
                state = "stopped"
            node = {
                "id": spec["id"],
                "lane": "ingress",
                "nodeType": "ingress",
                "host": spec.get("host") or (hosts[0]["id"] if hosts else "compute"),
                "hostName": spec.get("kind", "Ingress"),
                "label": spec["label"],
                "subtitle": spec.get("subtitle") or spec.get("kind", ""),
                "category": "ingress",
                "description": spec.get("description", ""),
                "state": state,
                "dormant": bool(spec.get("dormant")),
                "badges": [{"label": b, "kind": "port"} for b in (spec.get("badges") or [])[:4]],
                "endpoints": spec.get("endpoints") or [],
                "targets": targets,
                "selection": {"host": spec.get("host") or (hosts[0]["id"] if hosts else "compute"),
                              "category": "stacks", "name": spec["id"], "scope": "ingress"},
            }
            nodes.append(node)
            for t in targets:
                if t in stack_by_id:
                    add_edge(node["id"], t, "ingress", spec.get("edgeLabel", "routes"), stack_by_id[t]["state"])
    else:
        for st in stack_nodes:
            ports = st["metrics"].get("ports") or []
            if ports:
                iid = f"ingress:{st['id']}"
                nodes.append({
                    "id": iid,
                    "lane": "ingress",
                    "nodeType": "ingress",
                    "host": st["host"],
                    "hostName": "Published Ports",
                    "label": f"{st['label']} ({', '.join(ports[:2])})",
                    "subtitle": "Published container ports",
                    "category": "ingress",
                    "description": f"Published ports for {st['label']}: {', '.join(ports)}",
                    "state": st["state"],
                    "dormant": st["dormant"],
                    "badges": [{"label": p, "kind": "port"} for p in ports[:3]],
                    "endpoints": ports,
                    "targets": [st["id"]],
                    "selection": st["selection"],
                })
                add_edge(iid, st["id"], "ingress", ports[0], st["state"])

    # --- 3. Interconnect & Storage Lane ---
    link_nodes = []
    link_by_id = {}
    for spec in cfg.get("links", []):
        ep_details = []
        ep_states = []
        speeds = []
        mtus = []
        for ep in spec.get("endpoints", []):
            h = host_by_id.get(ep.get("host"))
            iface_name = ep.get("interface")
            telemetry = None
            if h:
                telemetry = next((i for i in h.get("interfaces", []) if i.get("name") == iface_name), None)
            if not h or not h.get("online"):
                ep_states.append("failed")
            elif not telemetry or telemetry.get("operstate") != "up":
                ep_states.append("failed")
            else:
                ok = True
                if spec.get("expectedSpeed") and telemetry.get("speed") and telemetry["speed"] < spec["expectedSpeed"]:
                    ok = False
                if spec.get("expectedMtu") and telemetry.get("mtu") and telemetry["mtu"] < spec["expectedMtu"]:
                    ok = False
                ep_states.append("running" if ok else "warning")
            if telemetry:
                if telemetry.get("speed"):
                    speeds.append(telemetry["speed"])
                if telemetry.get("mtu"):
                    mtus.append(telemetry["mtu"])
            ep_details.append({
                "host": ep.get("host"),
                "hostName": h.get("name", ep.get("host")) if h else ep.get("host"),
                "interface": iface_name,
                "address": ep.get("address", ""),
                "telemetry": telemetry,
            })
        state = "failed" if "failed" in ep_states else "warning" if "warning" in ep_states else "running" if ep_states else "unknown"
        min_speed = min(speeds) if speeds else None
        min_mtu = min(mtus) if mtus else None
        badges = []
        sp_label = _fmt_speed(min_speed)
        if sp_label:
            badges.append({"label": sp_label, "kind": state})
        if min_mtu:
            badges.append({"label": f"MTU {min_mtu}", "kind": state})
        link_node = {
            "id": spec["id"],
            "lane": "storage",
            "nodeType": "link",
            "host": spec.get("host") or (ep_details[0]["host"] if ep_details else "fabric"),
            "hostName": "Interconnect",
            "label": spec["label"],
            "subtitle": spec.get("subtitle") or " · ".join(f"{e['hostName']}:{e['interface']}" for e in ep_details),
            "category": "network",
            "description": spec.get("description", ""),
            "state": state,
            "dormant": False,
            "badges": badges,
            "metrics": {"speed": min_speed, "mtu": min_mtu},
            "endpoints": ep_details,
            "consumers": [],
            "selection": {"host": spec.get("host") or (hosts[0]["id"] if hosts else "compute"),
                          "category": "stacks", "name": spec["id"], "scope": "link"},
        }
        link_nodes.append(link_node)
        link_by_id[link_node["id"]] = link_node

    nodes.extend(link_nodes)

    disk_nodes = []
    disk_by_id = {}
    disk_by_host_mount = {}
    seen_disk_mounts = set()

    def add_disk_node(host, disk_obj, spec=None):
        spec = spec or {}
        mount = disk_obj["mount"]
        did = spec.get("id") or f"disk:{host['id']}:{mount}"
        if did in disk_by_id:
            return disk_by_id[did]
        pct = disk_obj.get("percent", 0)
        state = "failed" if not host.get("online") else "warning" if pct >= 85 else "running"
        badges = [
            {"label": f"{pct}% used", "kind": "warning" if pct >= 85 else "muted"},
            {"label": disk_obj.get("type", ""), "kind": "muted"},
        ]
        node = {
            "id": did,
            "lane": "storage",
            "nodeType": "disk",
            "host": host["id"],
            "hostName": host.get("name", host["id"]),
            "label": spec.get("label") or f"{host.get('name', host['id'])} {mount}",
            "subtitle": f"{mount} · {disk_obj.get('type', '')} · {pct}%",
            "category": spec.get("tier") or "storage",
            "description": spec.get("description") or disk_obj.get("device", ""),
            "state": state,
            "dormant": False,
            "badges": [b for b in badges if b["label"]],
            "metrics": {
                "percent": pct,
                "used": disk_obj.get("used"),
                "available": disk_obj.get("available"),
                "total": disk_obj.get("total"),
                "mount": mount,
                "device": disk_obj.get("device"),
                "fsType": disk_obj.get("type"),
            },
            "consumers": [],
            "selection": {"host": host["id"], "category": "disks", "name": mount, "scope": ""},
        }
        disk_nodes.append(node)
        disk_by_id[did] = node
        disk_by_host_mount[(host["id"], mount)] = node
        seen_disk_mounts.add((host["id"], mount))
        return node

    for spec in cfg.get("disks", []):
        h = host_by_id.get(spec.get("host"))
        if not h:
            continue
        d = next((x for x in h.get("disks", []) if x.get("mount") == spec.get("mount")), None)
        if d:
            add_disk_node(h, d, spec)

    if not cfg.get("disks"):
        skip_mounts = {"/boot", "/boot/efi", "/overlay", "/mnt/factory"}
        for h in hosts:
            for d in h.get("disks", []):
                m = d.get("mount", "")
                if (h["id"], m) in seen_disk_mounts:
                    continue
                if m in skip_mounts and d.get("percent", 0) < 85:
                    continue
                if d.get("type") in ("nfs", "nfs4", "cifs") and d.get("percent", 0) < 85:
                    continue
                add_disk_node(h, d)

    nodes.extend(disk_nodes)

    # Wire container mounts -> storage aliases / links / physical disks
    storage_aliases = cfg.get("storage_aliases", [])

    def record_consumer(node_obj, stack_node, s_member, mount):
        entry = {
            "host": stack_node["host"],
            "stackId": stack_node["id"],
            "stackLabel": stack_node["label"],
            "name": s_member["name"],
            "scope": s_member.get("scope", ""),
            "source": mount.get("source", ""),
            "destination": mount.get("destination", ""),
            "rw": bool(mount.get("rw", True)),
        }
        existing = {(c["stackId"], c["name"], c["source"]) for c in node_obj["consumers"]}
        if (entry["stackId"], entry["name"], entry["source"]) not in existing:
            node_obj["consumers"].append(entry)

    for st in stack_nodes:
        hid = st["host"]
        local_disks = sorted(
            [dn for dn in disk_nodes if dn["host"] == hid],
            key=lambda dn: len(dn["metrics"]["mount"]),
            reverse=True,
        )
        host_aliases = sorted(
            [al for al in storage_aliases if al.get("host", hid) == hid],
            key=lambda al: len(al.get("mount", "")),
            reverse=True,
        )
        for m_item in st["members"]:
            for mnt in m_item.get("mounts") or []:
                if mnt.get("type") != "bind":
                    continue
                src = mnt.get("source", "")
                if not src.startswith("/"):
                    continue
                matched_alias = next(
                    (al for al in host_aliases
                     if src == al["mount"] or src.startswith(al["mount"].rstrip("/") + "/")),
                    None,
                )
                if matched_alias:
                    via = matched_alias.get("viaLink")
                    targets = [t for t in matched_alias.get("targetDisks", []) if t in disk_by_id]
                    if via and via in link_by_id:
                        add_edge(st["id"], via, "storage", matched_alias.get("label") or matched_alias["mount"], link_by_id[via]["state"])
                        record_consumer(link_by_id[via], st, m_item, mnt)
                        for t in targets:
                            add_edge(via, t, "storage", matched_alias.get("linkLabel", ""), disk_by_id[t]["state"])
                            record_consumer(disk_by_id[t], st, m_item, mnt)
                    else:
                        for t in targets:
                            add_edge(st["id"], t, "storage", matched_alias.get("label") or matched_alias["mount"], disk_by_id[t]["state"])
                            record_consumer(disk_by_id[t], st, m_item, mnt)
                    continue
                matched_disk = next(
                    (dn for dn in local_disks
                     if src == dn["metrics"]["mount"] or (dn["metrics"]["mount"] != "/" and src.startswith(dn["metrics"]["mount"].rstrip("/") + "/")) or dn["metrics"]["mount"] == "/"),
                    None,
                )
                if matched_disk:
                    add_edge(st["id"], matched_disk["id"], "storage", matched_disk["metrics"]["mount"], matched_disk["state"])
                    record_consumer(matched_disk, st, m_item, mnt)

    # Configured extra storage edges (for host daemons / SMB shares / caches)
    for se in cfg.get("storage_edges", []):
        src = se.get("from")
        dst = se.get("to")
        if (src in stack_by_id or any(n["id"] == src for n in nodes)) and (dst in disk_by_id or dst in link_by_id):
            target_node = disk_by_id.get(dst) or link_by_id.get(dst)
            add_edge(src, dst, "storage", se.get("label", ""), target_node["state"])

    # --- 4. Protection Lane (Backups, Snapshots, Watchdogs, Off-Site) ---
    protection_specs = cfg.get("protection", [])
    claimed_backups = set()
    prot_nodes = []
    prot_by_id = {}

    if protection_specs:
        for spec in protection_specs:
            pid = spec["id"]
            hid = spec.get("host") or (hosts[0]["id"] if hosts else "compute")
            h = host_by_id.get(hid)
            kind = spec.get("kind", "backup")
            state = "unknown"
            last = None
            storage = None
            detail = spec.get("description", "")
            selection = {"host": hid, "category": "stacks", "name": pid, "scope": "protection"}

            if kind == "offsite":
                # Aggregate state from configured backup items if specified.
                src_states = []
                for bk_name in spec.get("fromBackups", []):
                    for host_obj in hosts:
                        found = next((b for b in host_obj.get("backups", []) if b["name"] == bk_name), None)
                        if found:
                            src_states.append(found.get("state", "unknown"))
                            if found.get("last") and (not last or found["last"] > last):
                                last = found["last"]
                state = "failed" if "failed" in src_states else "warning" if any(x in ("stale", "unknown") for x in src_states) else "running" if "running" in src_states else "completed" if src_states else "unknown"
                selection = {"host": hid, "category": "backups", "name": (spec.get("fromBackups") or [""])[0], "scope": "system"}
            elif spec.get("serviceName") and h:
                svc = next((s for s in h.get("services", []) if s["name"] == spec["serviceName"] and (not spec.get("scope") or s.get("scope") == spec["scope"])), None)
                if svc:
                    state = "failed" if svc.get("state") == "failed" or svc.get("result") not in ("success", "", "unknown") else "completed" if svc.get("state") in ("stopped", "completed") else svc.get("state")
                    last = svc.get("lastExit")
                    detail = svc.get("annotation", {}).get("purpose") or svc.get("description") or detail
                    selection = {"host": hid, "category": "services", "name": svc["name"], "scope": svc.get("scope", "")}
            elif spec.get("backupName") and h:
                bk = next((b for b in h.get("backups", []) if b["name"] == spec["backupName"]), None)
                if bk:
                    claimed_backups.add((hid, bk["name"], bk.get("scope", "")))
                    state = bk.get("state", "unknown")
                    last = bk.get("last")
                    storage = bk.get("storage")
                    detail = bk.get("annotation", {}).get("purpose") or bk.get("detail") or detail
                    selection = {"host": hid, "category": "backups", "name": bk["name"], "scope": bk.get("scope", "")}

            badges = [{"label": state, "kind": state}]
            pnode = {
                "id": pid,
                "lane": "protection",
                "nodeType": kind,
                "host": hid,
                "hostName": h.get("name", hid) if h else hid,
                "label": spec["label"],
                "subtitle": spec.get("subtitle") or kind,
                "category": kind,
                "description": detail,
                "state": state,
                "dormant": False,
                "badges": badges,
                "metrics": {"last": last, "bytes": (storage or {}).get("bytes"), "storageLabel": (storage or {}).get("label")},
                "selection": selection,
            }
            prot_nodes.append(pnode)
            prot_by_id[pid] = pnode

        for spec in protection_specs:
            pid = spec["id"]
            pnode = prot_by_id[pid]
            for s in spec.get("sources", []):
                if s in stack_by_id or s in disk_by_id or s in link_by_id or s in prot_by_id:
                    add_edge(s, pid, "backup", spec.get("sourceLabel", ""), pnode["state"])
            for t in spec.get("targets", []):
                if t in disk_by_id or t in link_by_id or t in prot_by_id:
                    add_edge(pid, t, "backup", spec.get("targetLabel", ""), pnode["state"])
    else:
        for h in hosts:
            for b in h.get("backups", []):
                if b.get("plumbing") and b.get("state") != "failed":
                    continue
                pid = f"backup:{h['id']}:{b['name']}"
                pnode = {
                    "id": pid,
                    "lane": "protection",
                    "nodeType": "backup",
                    "host": h["id"],
                    "hostName": h.get("name", h["id"]),
                    "label": b["name"],
                    "subtitle": (b.get("storage") or {}).get("label") or b.get("scope", "backup"),
                    "category": "backup",
                    "description": b.get("annotation", {}).get("purpose") or b.get("detail", ""),
                    "state": b.get("state", "unknown"),
                    "dormant": False,
                    "badges": [{"label": b.get("state", "unknown"), "kind": b.get("state", "unknown")}],
                    "metrics": {"last": b.get("last"), "bytes": (b.get("storage") or {}).get("bytes"), "storageLabel": (b.get("storage") or {}).get("label")},
                    "selection": {"host": h["id"], "category": "backups", "name": b["name"], "scope": b.get("scope", "")},
                }
                prot_nodes.append(pnode)
                for dn in disk_nodes:
                    if dn["host"] == h["id"]:
                        add_edge(dn["id"], pid, "backup", "", pnode["state"])
                        break

    nodes.extend(prot_nodes)

    all_docker = [s for h in hosts for s in h.get("services", []) if s.get("kind") == "docker"]
    all_backups = [b for h in hosts for b in h.get("backups", []) if not b.get("plumbing") or b.get("state") == "failed"]
    link_state = "running"
    link_summary = "No configured links"
    if link_nodes:
        link_state = _agg_state([ln["state"] for ln in link_nodes])
        ln0 = link_nodes[0]
        sp = _fmt_speed(ln0["metrics"].get("speed"))
        mtu = ln0["metrics"].get("mtu")
        link_summary = " · ".join(x for x in [sp, f"MTU {mtu}" if mtu else None, ln0["state"]] if x)

    failed_services = sum(1 for h in hosts for s in h.get("services", []) if s.get("state") == "failed")
    disk_alerts = sum(1 for h in hosts for d in h.get("disks", []) if d.get("percent", 0) >= 85)
    backup_alerts = sum(1 for b in all_backups if b.get("state") in ("failed", "stale", "unknown"))

    return {
        "lanes": [
            {"id": "ingress", "title": "Access & Ingress", "subtitle": "Tailnet, Tunnels & Ports"},
            {"id": "compute", "title": "Compute & Stacks", "subtitle": "Stacks & Host Daemons"},
            {"id": "storage", "title": "Interconnect & Storage", "subtitle": "Fabric Links & Storage Tiers"},
            {"id": "protection", "title": "Backups & Watchdogs", "subtitle": "Snapshots, Restic & Off-site"},
        ],
        "nodes": nodes,
        "edges": edges,
        "summary": {
            "hostsOnline": sum(1 for h in hosts if h.get("online")),
            "hostsTotal": len(hosts),
            "activeStacks": sum(1 for st in stack_nodes if not st["dormant"]),
            "dormantStacks": sum(1 for st in stack_nodes if st["dormant"]),
            "containersRunning": sum(1 for c in all_docker if c.get("state") == "running"),
            "containersTotal": len(all_docker),
            "failedCount": failed_services + sum(1 for h in hosts if not h.get("online")) + backup_alerts,
            "diskAlerts": disk_alerts,
            "linkState": link_state,
            "linkSummary": link_summary,
            "backupsHealthy": sum(1 for b in all_backups if b.get("state") in ("completed", "running")),
            "backupsTotal": len(all_backups),
        },
    }
