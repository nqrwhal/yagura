"""Dependency-free Linux collector, also sent over SSH on stdin.

Only allowlisted, read-only commands are executed. No container environment,
unit command lines, logs, credentials, or cron arguments leave the host.
"""
import base64
import datetime
import glob
import json
import os
import pathlib
import re
import shutil
import socket
import subprocess
import sys
import time

PLUMBING_PREFIXES = (
    "org.gnome.", "org.freedesktop.", "gvfs-", "xdg-", "gnome-session",
    "gnome-initial-setup", "gnome-keyring", "gnome-software", "gnome-disk-utility",
    "pipewire", "wireplumber", "pulseaudio", "at-spi", "dbus", "dconf",
    "evolution-", "speech-dispatcher", "ubuntu-insights", "ubuntu-report",
    "update-notifier", "apt-daily", "man-db", "motd-news", "sysstat",
    "e2scrub", "xfs_scrub", "fstrim", "logrotate", "dpkg-db-backup",
    "anacron", "crontab:", "phpsessionclean", "php:", "systemd-",
    "getty@", "serial-getty@", "container-getty@", "user@", "user-runtime-dir@",
    "kmod-", "plymouth-", "apparmor", "polkit", "udisks2", "upower",
    "colord", "modemmanager", "wpa_supplicant", "avahi-daemon", "accounts-daemon",
    "rtkit-daemon", "switcheroo-control", "power-profiles-daemon", "bolt",
    "fwupd", "packagekit", "unattended-upgrades", "apport", "whoopsie",
    "kerneloops", "irqbalance", "multipathd", "open-iscsi", "lvm2-", "dm-event",
    "finalrd", "console-setup", "keyboard-setup", "setvtrgb", "grub-",
    "secureboot-", "ua-timer", "snapd", "launchpadlib-", "pk-debconf",
    "dirmngr", "gpg-agent", "keyboxd", "gcr-ssh-agent", "ssh-agent",
    "localsearch", "thunar", "mpris-proxy", "filter-chain", "spice-vdagent",
    "user-dirs-update", "cups", "alsa-", "bluetooth", "rsyslog", "cron.service",
    "ssh.service", "sshd.service", "networkd-dispatcher", "thermald", "acpid",
    "irq", "blk-availability", "setserial", "plymouth", "initrd-",
    "auditd", "auth-rpcgss", "cloud-", "connman", "console-screen", "dmesg",
    "emergency", "fcoe", "firewalld", "getty-static", "gpu-manager", "grub2",
    "gssproxy", "hv_kvp", "ifupdown", "iscsi", "kbd", "kdump", "kexec",
    "ldconfig", "lm-sensors", "mdadm-", "mkinitcpio", "modprobe@", "netevent",
    "netfilter-", "netplan-", "nfs-utils", "nslcd", "ntp", "nvmef", "nvmf-",
    "oem-config", "open-vm-tools", "openntpd", "openvpn", "ovsdb-", "pollinate",
    "qemu-kvm", "rbdmap", "rc-local", "rescue", "rpc-", "rpcbind", "sshd-",
    "sshd@", "ssl-cert", "sssd", "system76-power", "tlp", "tpm-", "tuned",
    "ua-", "ubuntu-advantage", "ufw", "user-session-migration", "uuidd",
    "vgauth", "winbind", "zfs-", "gnome-remote-desktop.service",
    "networking.service", "networkmanager-wait-online", "earlyoom",
)

USER_VISIBLE_DESKTOP_UNITS = {
    "gnome-remote-desktop-headless.service",
    "gnome-headless-session.service",
}

SENSITIVE_MOUNT_RE = re.compile(
    r"(?i)(?:^|/)(?:\.?secrets?|tokens?|passwords?|credentials?|cookies|auths|\.env|private[_-]?key|\.cloudflared)(?:/|$)"
)
IGNORED_MOUNT_DESTS = {"/etc/localtime", "/etc/hosts", "/etc/resolv.conf", "/etc/hostname", "/run/dbus"}
IFACE_RE = re.compile(r"^[A-Za-z0-9._-]{1,32}$")
# A snapshot name such as "data-2026-01-31" or "data-2026-01-31_0430".
NAME_TIME_RE = re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?:[T_ -](\d{2})[:-]?(\d{2}))?")


def is_plumbing(name, kind, scope="", state="running"):
    if kind == "docker" or state == "failed":
        return False
    low = (name or "").lower()
    if low in USER_VISIBLE_DESKTOP_UNITS:
        return False
    if low.startswith(PLUMBING_PREFIXES):
        return True
    if kind == "systemd" and scope == "system" and (
        low.startswith(("snap.", "systemd@", "dracut-")) or low in ("snapd.service", "snapd.seeded.service")
    ):
        return True
    return False


def run(args, warnings, capability, timeout=8):
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=timeout,
                                env={**os.environ, "LC_ALL": "C"})
        if result.returncode:
            warnings.append(capability + " unavailable (permissions or unsupported command)")
            return ""
        return result.stdout
    except (OSError, subprocess.TimeoutExpired):
        warnings.append(capability + " unavailable (missing command or timeout)")
        return ""


def safe_description(value):
    # systemd-run defaults its Description to the entire command line.
    return "Transient service" if value.startswith("[systemd-run]") else value


def service_state(active, sub, result="success"):
    if active == "failed":
        return "failed"
    if active in ("active", "reloading", "activating"):
        return "running" if sub != "exited" else "completed"
    return "stopped"


def systemd(scope, warnings):
    prefix = ["systemctl"] + (["--user"] if scope == "user" else [])
    props = "Id,Description,ActiveState,SubState,UnitFileState,Result,ExecMainStatus,ExecMainExitTimestamp,ActiveEnterTimestamp,NRestarts"
    output = run(prefix + ["show", "--all", "--type=service", "--no-pager", "--property=" + props],
                 warnings, scope + " services")
    services = []
    for block in output.strip().split("\n\n"):
        item = dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
        if not item.get("Id"):
            continue
        state = service_state(item.get("ActiveState"), item.get("SubState"))
        name = item["Id"]
        services.append({"name": name, "description": safe_description(item.get("Description", "")),
                         "kind": "systemd", "scope": scope,
                         "state": state,
                         "detail": item.get("SubState", "unknown"),
                         "enabled": item.get("UnitFileState", "unknown"),
                         "result": item.get("Result", "unknown"),
                         "exitCode": item.get("ExecMainStatus", ""),
                         "lastExit": item.get("ExecMainExitTimestamp", ""),
                         "since": item.get("ActiveEnterTimestamp", ""),
                         "restarts": int(item.get("NRestarts") or 0),
                         "plumbing": is_plumbing(name, "systemd", scope, state)})
    # A failed mount, timer or socket matters as much as a failed service.
    for line in run(prefix + ["list-units", "--failed", "--no-legend", "--plain", "--no-pager"],
                    warnings, scope + " failed units").splitlines():
        fields = line.split()
        if len(fields) >= 4 and not fields[0].endswith(".service"):
            services.append({"name": fields[0], "description": "Failed " + fields[0].rsplit(".", 1)[-1] + " unit",
                             "kind": "systemd", "scope": scope, "state": "failed", "detail": fields[3],
                             "enabled": "unknown", "result": fields[3], "exitCode": "", "lastExit": "", "since": "",
                             "restarts": 0, "plumbing": False})
    raw = run(prefix + ["list-timers", "--all", "--output=json", "--no-pager"], warnings, scope + " timers")
    timers = []
    try:
        for item in json.loads(raw or "[]"):
            def stamp(value):
                return value / 1_000_000 if isinstance(value, (int, float)) and 0 < value < 1e18 else None
            unit = item["unit"]
            timers.append({"name": unit, "target": item.get("activates", ""),
                           "scope": scope, "kind": "timer", "next": stamp(item.get("next")),
                           "last": stamp(item.get("last")),
                           "plumbing": is_plumbing(unit, "timer", scope)})
    except (ValueError, KeyError, TypeError):
        warnings.append(scope + " timer format unsupported")
    return services, timers


def disks(warnings):
    raw = run(["df", "-PT", "-k", "-x", "tmpfs", "-x", "devtmpfs", "-x", "squashfs", "-x", "overlay", "-x", "efivarfs"],
              warnings, "storage")
    result = []
    for line in raw.splitlines()[1:]:
        parts = line.split(None, 6)
        if len(parts) != 7:
            continue
        try:
            result.append({"device": parts[0], "type": parts[1], "total": int(parts[2]) * 1024,
                           "used": int(parts[3]) * 1024, "available": int(parts[4]) * 1024,
                           "percent": int(parts[5].rstrip("%")), "mount": parts[6]})
        except ValueError:
            continue
    return result


def _format_ports(raw_ports):
    ports = []
    seen = set()
    for cport, bindings in (raw_ports or {}).items():
        if not bindings:
            continue
        for b in bindings:
            hp = str(b.get("HostPort") or "")
            if not hp:
                continue
            hip = str(b.get("HostIp") or "")
            if hip in ("", "0.0.0.0", "::"):
                label = f"{hp}->{cport}"
            elif hip.startswith("100."):
                label = f"tailnet:{hp}->{cport}"
            else:
                label = f"{hip}:{hp}->{cport}"
            if label not in seen:
                seen.add(label)
                ports.append(label)
    return ports


def _sanitize_mounts(raw_mounts):
    mounts = []
    for m in raw_mounts or []:
        mtype = m.get("Type", "")
        if mtype not in ("bind", "volume"):
            continue
        dst = str(m.get("Destination") or "")
        src = str(m.get("Source") or m.get("Name") or "")
        if not dst or dst in IGNORED_MOUNT_DESTS:
            continue
        if SENSITIVE_MOUNT_RE.search(src) or SENSITIVE_MOUNT_RE.search(dst) or ".env" in os.path.basename(src):
            continue
        mounts.append({
            "source": src,
            "destination": dst,
            "rw": bool(m.get("RW", True)),
            "type": mtype,
        })
    return mounts


def _extract_container_meta(raw_list):
    inspected = {}
    id_map = {}
    objs = []
    for line in raw_list:
        try:
            c = json.loads(line)
        except ValueError:
            continue
        if not isinstance(c, dict) or ("Config" not in c and "HostConfig" not in c):
            continue
        name = str(c.get("Name") or "").lstrip("/")
        if not name:
            continue
        cid = str(c.get("Id") or "")
        if cid:
            id_map[cid] = name
            id_map[cid[:12]] = name
        objs.append((name, c))
    for name, c in objs:
        cfg = c.get("Config") or {}
        labels = cfg.get("Labels") or {}
        state_obj = c.get("State") or {}
        hc = c.get("HostConfig") or {}
        ns = c.get("NetworkSettings") or {}
        net_mode = str(hc.get("NetworkMode") or "")
        if net_mode.startswith("container:"):
            target = net_mode.split(":", 1)[1]
            net_mode = "container:" + id_map.get(target, id_map.get(target[:12], target[:12]))
        inspected[name] = {
            "project": labels.get("com.docker.compose.project", ""),
            "composeService": labels.get("com.docker.compose.service", ""),
            "health": (state_obj.get("Health") or {}).get("Status"),
            "restarts": int(c.get("RestartCount") or 0),
            "networkMode": net_mode,
            "networks": sorted((ns.get("Networks") or {}).keys()),
            "ports": _format_ports(ns.get("Ports")),
            "mounts": _sanitize_mounts(c.get("Mounts")),
        }
    return inspected


def docker(warnings):
    if not shutil.which("docker"):
        return []
    raw = run(["docker", "ps", "-a", "--format", "{{json .}}"], warnings, "containers")
    parsed = []
    names = []
    for line in raw.splitlines():
        try:
            item = json.loads(line)
            if "Names" not in item:
                continue
            parsed.append(item)
            names.append(item["Names"])
        except (ValueError, KeyError):
            warnings.append("A container record could not be parsed")
    meta_by_name = {}
    if names:
        inspect_raw = run(["docker", "inspect", "--type=container", "--format", "{{json .}}", "--", *names],
                          warnings, "container metadata", timeout=12)
        if inspect_raw:
            meta_by_name = _extract_container_meta(inspect_raw.splitlines())
    result = []
    for item in parsed:
        name = item["Names"]
        status = item.get("Status", "")
        state = "running" if item.get("State") == "running" else "stopped"
        if "unhealthy" in status.lower() or item.get("State") in ("dead", "restarting"):
            state = "failed"
        entry = {"name": name, "description": item.get("Image", ""),
                 "kind": "docker", "scope": "container", "state": state,
                 "detail": status, "enabled": "—", "result": "", "since": item.get("RunningFor", ""),
                 "plumbing": False}
        if name in meta_by_name:
            entry.update(meta_by_name[name])
        result.append(entry)
    return result


def cron(warnings):
    # Deliberately omit command/arguments; cron entries can contain inline secrets.
    sources = []
    try:
        result = subprocess.run(["crontab", "-l"], capture_output=True, text=True, timeout=5)
        if result.returncode == 0:
            sources.append(("user crontab", result.stdout, False))
    except (OSError, subprocess.TimeoutExpired):
        pass
    for name in ["/etc/crontab"] + sorted(glob.glob("/etc/cron.d/*")):
        try:
            sources.append((pathlib.Path(name).name, pathlib.Path(name).read_text(), True))
        except (OSError, UnicodeError):
            continue
    jobs = []
    for source, content, system in sources:
        for number, line in enumerate(content.splitlines(), 1):
            line = line.strip()
            if not line or line.startswith("#") or re.match(r"\w+=", line):
                continue
            fields = line.split()
            count = 1 if line.startswith("@") else 5
            if len(fields) > count + int(system):
                job_name = source + ":" + str(number)
                scope = "system" if system else "user"
                jobs.append({"name": job_name, "kind": "cron", "scope": scope,
                             "schedule": " ".join(fields[:count]), "target": "Command hidden for privacy",
                             "last": None, "next": None,
                             "plumbing": is_plumbing(job_name, "cron", scope)})
    return jobs


def name_time(name):
    """Local time embedded in a snapshot name, or None.

    A btrfs snapshot keeps its source directory's timestamps, so its mtime says
    when the source last changed, not when the snapshot was taken.
    """
    match = NAME_TIME_RE.search(name)
    if not match:
        return None
    try:
        return datetime.datetime(*(int(part or 0) for part in match.groups())).timestamp()
    except (ValueError, OverflowError, OSError):
        return None


def collect_interfaces(names):
    result = []
    for iface in names or []:
        if not isinstance(iface, str) or not IFACE_RE.fullmatch(iface):
            continue
        base = pathlib.Path("/sys/class/net") / iface
        if not base.is_dir():
            continue
        info = {"name": iface, "operstate": "unknown", "speed": None, "mtu": None}
        for field, conv in (("operstate", str), ("speed", int), ("mtu", int)):
            try:
                val = conv((base / field).read_text().strip())
                if field == "speed" and val < 0:
                    val = None
                info[field] = val
            except (OSError, ValueError):
                pass
        result.append(info)
    return result


def collect(options=None):
    options = options or {}
    warnings = []
    services, timers = [], []
    for scope in options.get("scopes", ["system", "user"]):
        found, scheduled = systemd(scope, warnings)
        services.extend(found)
        timers.extend(scheduled)
    services.extend(docker(warnings))
    timers.extend(cron(warnings))
    memory = {}
    try:
        values = dict((k, int(v.split()[0]) * 1024) for k, v in
                      (line.split(":", 1) for line in pathlib.Path("/proc/meminfo").read_text().splitlines()))
        memory = {"total": values["MemTotal"], "used": values["MemTotal"] - values["MemAvailable"]}
    except (OSError, ValueError, KeyError):
        warnings.append("Memory metrics unavailable")
    uptime = None
    try:
        uptime = float(pathlib.Path("/proc/uptime").read_text().split()[0])
    except (OSError, ValueError):
        pass
    backups = []
    pattern = options.get("backup_pattern", "backup|restic|offsite|rclone")
    for service in services:
        if service["kind"] == "systemd" and re.search(pattern, service["name"], re.I):
            # A successful unit exit is not proof of a restorable backup.
            backups.append({"name": service["name"], "scope": service["scope"],
                            "state": "failed" if service["state"] == "failed" or service["result"] not in ("success", "", "unknown") else
                                     "running" if service["state"] == "running" else
                                     "completed" if service.get("lastExit") else "unknown",
                            "result": service["result"], "last": service.get("lastExit", ""),
                            "plumbing": bool(service.get("plumbing", False)),
                            "detail": "Unit result only · restore integrity not verified"})
    for artifact in options.get("backup_artifacts", []):
        item = {"name": artifact["name"], "scope": "artifact", "state": "unknown", "last": None,
                "plumbing": False, "detail": "Artifact recency only · restore integrity not verified"}
        max_age = artifact.get("max_age_hours", 36) * 3600
        if "latest_dir" in artifact:
            base = pathlib.Path(os.path.expanduser(artifact["latest_dir"]))
            prefix = artifact.get("prefix", "")
            candidates = []
            try:
                if base.is_dir():
                    for entry in base.iterdir():
                        if entry.name.startswith("."):
                            continue
                        if prefix and not entry.name.startswith(prefix):
                            continue
                        try:
                            candidates.append((name_time(entry.name) or entry.stat().st_mtime, entry.name))
                        except OSError:
                            continue
                if candidates:
                    taken, latest_name = max(candidates)
                    item["last"] = taken
                    item["state"] = "completed" if time.time() - taken < max_age else "stale"
                    item["detail"] = f"Latest snapshot: {latest_name} · restore integrity not verified"
                else:
                    item["detail"] = "No matching snapshot entries found"
            except OSError:
                item["detail"] = "Snapshot directory inaccessible"
        else:
            try:
                info = pathlib.Path(os.path.expanduser(artifact["path"])).stat()
                item["last"] = info.st_mtime
                item["state"] = "completed" if time.time() - info.st_mtime < max_age else "stale"
            except OSError:
                item["detail"] = "Artifact missing or inaccessible"
        backups.append(item)
    return {"collectedAt": time.time(), "hostname": socket.gethostname(), "uptime": uptime,
            "load": list(os.getloadavg()), "cores": os.cpu_count() or 1, "memory": memory,
            "interfaces": collect_interfaces(options.get("interfaces", [])),
            "services": services, "schedules": timers, "disks": disks(warnings), "backups": backups,
            "warnings": sorted(set(warnings))}


def diagnostics(options):
    """Selected state only: never return environment, command lines or logs."""
    warnings = []
    name = options["name"]
    if options["kind"] == "docker":
        raw = run(["docker", "inspect", "--type=container", "--format", "{{json .}}", "--", name], warnings, "container diagnostics")
        try:
            c = json.loads(raw)
            cfg = c.get("Config") or {}
            labels = cfg.get("Labels") or {}
            state_obj = c.get("State") or {}
            health = state_obj.get("Health") or {}
            hc = c.get("HostConfig") or {}
            ns = c.get("NetworkSettings") or {}
            net_mode = str(hc.get("NetworkMode") or "")
            if net_mode.startswith("container:"):
                cid = net_mode.split(":", 1)[1]
                target = run(["docker", "inspect", "--type=container", "--format", "{{.Name}}", "--", cid], [], "network parent", timeout=4).strip().lstrip("/")
                net_mode = "container:" + (target or cid[:12])
            fields = {
                "state": state_obj.get("Status"),
                "running": state_obj.get("Running"),
                "exitCode": state_obj.get("ExitCode"),
                "oomKilled": state_obj.get("OOMKilled"),
                "pid": state_obj.get("Pid"),
                "started": state_obj.get("StartedAt"),
                "finished": state_obj.get("FinishedAt"),
                "restarts": c.get("RestartCount"),
                "image": cfg.get("Image"),
                "project": labels.get("com.docker.compose.project", ""),
                "composeService": labels.get("com.docker.compose.service", ""),
                "restartPolicy": (hc.get("RestartPolicy") or {}).get("Name"),
                "networkMode": net_mode,
                "networks": sorted((ns.get("Networks") or {}).keys()),
                "ports": _format_ports(ns.get("Ports")),
                "mounts": _sanitize_mounts(c.get("Mounts")),
                "health": health.get("Status", "not configured"),
                "failingStreak": health.get("FailingStreak", 0),
            }
        except ValueError:
            fields = {}
    else:
        props = "Id,Description,Documentation,ActiveState,SubState,Result,UnitFileState,ExecMainCode,ExecMainStatus,NRestarts,MainPID,MemoryCurrent,TasksCurrent,CPUUsageNSec,ActiveEnterTimestamp,InactiveEnterTimestamp,ExecMainExitTimestamp,ConditionResult,AssertResult,FragmentPath,TriggeredBy,Triggers,Requires,Wants,After"
        prefix = ["systemctl"] + (["--user"] if options.get("scope") == "user" else [])
        raw = run(prefix + ["show", "--no-pager", "--property=" + props, "--", name], warnings, "unit diagnostics")
        fields = dict(line.split("=", 1) for line in raw.splitlines() if "=" in line)
        if "Description" in fields:
            fields["Description"] = safe_description(fields["Description"])
    return {"fields": fields, "warnings": warnings, "collectedAt": time.time()}


def usage(options):
    result = {}
    for name, settings in options.get("backups", {}).items():
        paths = settings.get("storage_paths", [])
        if not paths:
            continue
        warnings = []
        total, complete = 0, True
        for path in paths:
            raw = run(["du", "-sk", "--", os.path.expanduser(path)], warnings, "backup storage", timeout=15)
            try:
                total += int(raw.split()[0]) * 1024
            except (ValueError, IndexError):
                complete = False
        result[name] = {"bytes": total if complete else None, "measuredAt": time.time(),
                        "label": settings.get("storage_label", "Local"), "warnings": sorted(set(warnings))}
    return result


if __name__ == "__main__":
    settings = json.loads(base64.b64decode(sys.argv[1])) if len(sys.argv) > 1 else {}
    operation = settings.pop("operation", "snapshot")
    print(json.dumps(diagnostics(settings) if operation == "detail" else usage(settings) if operation == "usage" else collect(settings)))
