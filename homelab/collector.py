"""Dependency-free Linux collector, also sent over SSH on stdin.

Only allowlisted, read-only commands are executed. No container environment,
unit command lines, logs, credentials, or cron arguments leave the host.
"""
import base64
import datetime as dt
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
    props = "Id,Description,ActiveState,SubState,UnitFileState,Result,ExecMainStatus,ExecMainExitTimestamp,ActiveEnterTimestamp"
    output = run(prefix + ["show", "--all", "--type=service", "--no-pager", "--property=" + props],
                 warnings, scope + " services")
    services = []
    for block in output.strip().split("\n\n"):
        item = dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
        if not item.get("Id"):
            continue
        services.append({"name": item["Id"], "description": safe_description(item.get("Description", "")),
                         "kind": "systemd", "scope": scope,
                         "state": service_state(item.get("ActiveState"), item.get("SubState")),
                         "detail": item.get("SubState", "unknown"),
                         "enabled": item.get("UnitFileState", "unknown"),
                         "result": item.get("Result", "unknown"),
                         "exitCode": item.get("ExecMainStatus", ""),
                         "lastExit": item.get("ExecMainExitTimestamp", ""),
                         "since": item.get("ActiveEnterTimestamp", "")})
    raw = run(prefix + ["list-timers", "--all", "--output=json", "--no-pager"], warnings, scope + " timers")
    timers = []
    try:
        for item in json.loads(raw or "[]"):
            def stamp(value):
                return value / 1_000_000 if isinstance(value, (int, float)) and 0 < value < 1e18 else None
            timers.append({"name": item["unit"], "target": item.get("activates", ""),
                           "scope": scope, "kind": "timer", "next": stamp(item.get("next")),
                           "last": stamp(item.get("last"))})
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


def docker(warnings):
    if not shutil.which("docker"):
        return []
    raw = run(["docker", "ps", "-a", "--format", "{{json .}}"], warnings, "containers")
    result = []
    for line in raw.splitlines():
        try:
            item = json.loads(line)
            status = item.get("Status", "")
            state = "running" if item.get("State") == "running" else "stopped"
            if "unhealthy" in status.lower() or item.get("State") in ("dead", "restarting"):
                state = "failed"
            result.append({"name": item["Names"], "description": item.get("Image", ""),
                           "kind": "docker", "scope": "container", "state": state,
                           "detail": status, "enabled": "—", "result": "", "since": item.get("RunningFor", "")})
        except (ValueError, KeyError):
            warnings.append("A container record could not be parsed")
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
                jobs.append({"name": source + ":" + str(number), "kind": "cron", "scope": "system" if system else "user",
                             "schedule": " ".join(fields[:count]), "target": "Command hidden for privacy", "last": None, "next": None})
    return jobs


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
                            "detail": "Unit result only · restore integrity not verified"})
    for artifact in options.get("backup_artifacts", []):
        item = {"name": artifact["name"], "scope": "artifact", "state": "unknown", "last": None,
                "detail": "Artifact recency only · restore integrity not verified"}
        try:
            info = pathlib.Path(os.path.expanduser(artifact["path"])).stat()
            item["last"] = info.st_mtime
            item["state"] = "completed" if time.time() - info.st_mtime < artifact.get("max_age_hours", 36) * 3600 else "stale"
        except OSError:
            item["detail"] = "Artifact missing or inaccessible"
        backups.append(item)
    return {"collectedAt": time.time(), "hostname": socket.gethostname(), "uptime": uptime,
            "load": list(os.getloadavg()), "cores": os.cpu_count() or 1, "memory": memory,
            "services": services, "schedules": timers, "disks": disks(warnings), "backups": backups,
            "warnings": sorted(set(warnings))}


def diagnostics(options):
    """Selected state only: never return environment, command lines or logs."""
    warnings = []
    name = options["name"]
    if options["kind"] == "docker":
        template = '{"state":{{json .State.Status}},"running":{{json .State.Running}},"exitCode":{{json .State.ExitCode}},"oomKilled":{{json .State.OOMKilled}},"pid":{{json .State.Pid}},"started":{{json .State.StartedAt}},"finished":{{json .State.FinishedAt}},"restarts":{{json .RestartCount}},"image":{{json .Config.Image}},"restartPolicy":{{json .HostConfig.RestartPolicy.Name}},"health":{{if .State.Health}}{{json .State.Health.Status}}{{else}}"not configured"{{end}},"failingStreak":{{if .State.Health}}{{json .State.Health.FailingStreak}}{{else}}0{{end}}}'
        raw = run(["docker", "inspect", "--type=container", "--format", template, "--", name], warnings, "container diagnostics")
        try:
            fields = json.loads(raw)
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
