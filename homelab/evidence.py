"""Bounded, read-only service evidence. Also runs standalone over the SSH transport.

Only operator-configured source roots are eligible. No model-supplied command,
absolute path, regular expression, environment read, or network request exists.
"""
import base64
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import selectors
import shlex
import stat
import subprocess
import sys
import time

MAX_FILE = 256_000
MAX_FILES = 400
MAX_LINES = 100
MAX_TEXT = 10_000
EXTENSIONS = {".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".go", ".rs", ".sh", ".bash", ".md", ".toml", ".yaml", ".yml", ".css", ".html", ".sql", ".service", ".timer"}
NAMES = {"Dockerfile", "Makefile", "requirements.txt", "package.json", "go.mod", "go.sum"}
EXCLUDED = {"node_modules", "vendor", "dist", "build", "data", "logs", "backups", "uploads", "cache", "__pycache__", "venv", "credentials", "secrets"}
SENSITIVE = re.compile(r"(?i)(?:^|[._-])(?:env|secret|secrets|credentials|cookies|sessions|token|tokens|password|passwords|private[-_]?key)(?:$|[._-])")
CREDENTIAL = r"(?:api[_-]?key|access[_-]?key|secret|token|password|passwd|authorization|cookie|credential|private[_-]?key)"


def redact(text):
    # Preserve newlines: source line numbers must refer to the original file.
    text = re.sub(r"-----BEGIN [^-]*(?:PRIVATE KEY|CERTIFICATE)-----[\s\S]*?(?:-----END [^-]+-----|$)",
                  lambda m: re.sub(r"[^\n]+", "[redacted]", m[0]), text)
    text = re.sub(r"(?i)(" + CREDENTIAL + r"[\w-]*[\"']?\s*[:=]\s*)([\"'`])([\s\S]{0,4096}?)\2",
                  lambda m: m[1] + m[2] + re.sub(r"[^\n]+", "[redacted]", m[3]) + m[2], text)
    result = []
    for line in text.splitlines():
        if re.search(r"(?i)(?:\b[\w-]*" + CREDENTIAL + r"[\w-]*[\"']?\s*[:=]|\b(?:Environment|EnvironmentFile|PassEnvironment|LoadCredential|SetCredential)\s*=|--[\w-]*(?:token|password|secret|api-key)\b)", line):
            line = "[redacted credential-bearing line]"
        line = re.sub(r"(?i)\bBearer\s+\S+|\b(?:sk|ghp|github_pat|AKIA)[-_][A-Za-z0-9_-]{12,}|\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+", "[redacted]", line)
        line = re.sub(r"\bAKIA[A-Z0-9]{16}\b|([\"'])[A-Za-z0-9_+=/-]{32,}\1", "[redacted]", line)
        line = re.sub(r"https?://[^\s\"'<>]*[?@][^\s\"'<>]*|[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}|[\w.-]+\.ts\.net", "[redacted]", line)
        line = re.sub(r"\b100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3}\b", "[tailnet-host]", line)
        result.append(line[:1000])
    return "\n".join(result)


def command(argv, limit=20_000, merge_stderr=False):
    """No shell; bound elapsed time AND pipe bytes before buffering stdout."""
    process = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT if merge_stderr else subprocess.DEVNULL)
    output, deadline = bytearray(), time.monotonic() + 4
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            while time.monotonic() < deadline and len(output) <= limit:
                if not selector.select(max(0, deadline - time.monotonic())):
                    break
                chunk = os.read(process.stdout.fileno(), min(4096, limit + 1 - len(output)))
                if not chunk:
                    process.wait(timeout=1)
                    return output[:limit].decode("utf-8", "replace") if process.returncode == 0 else None
                output.extend(chunk)
        return output[:limit].decode("utf-8", "replace") if len(output) > limit else None
    finally:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=1)
        process.stdout.close()


def allowed(path):
    p = PurePosixPath(path)
    return (bool(path) and len(path) <= 240 and re.fullmatch(r"[A-Za-z0-9_@./+ -]+", path) is not None and not p.is_absolute()
            and all(part not in (".", "..") and not part.startswith(".") and part not in EXCLUDED
                    and not SENSITIVE.search(part) for part in path.split("/"))
            and (p.suffix.lower() in EXTENSIONS or p.name in NAMES))


def read_file(root, path):
    """Walk descriptors with O_NOFOLLOW, including directories (no symlink race)."""
    if not allowed(path):
        raise ValueError("File is outside the source allowlist")
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        parts = path.split("/")
        for part in parts[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        file_fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        with os.fdopen(file_fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_FILE:
                raise ValueError("File is not a bounded regular source file")
            raw = stream.read(MAX_FILE + 1)
            if len(raw) > MAX_FILE or b"\0" in raw:
                raise ValueError("File is not bounded text")
        return raw.decode("utf-8"), info.st_mtime
    finally:
        os.close(fd)


def catalog(root):
    files, pending, visited, examined = [], [()], 0, 0
    root_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        while pending:
            parts = pending.pop()
            visited += 1
            if visited > 120:
                return sorted(files), True
            fd = os.dup(root_fd)
            try:
                for part in parts:
                    child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                    os.close(fd)
                    fd = child
                with os.scandir(fd) as entries:
                    for entry in entries:
                        examined += 1
                        if examined > 2000:
                            return sorted(files), True
                        if entry.name.startswith(".") or entry.name in EXCLUDED or SENSITIVE.search(entry.name) or entry.is_symlink():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            pending.append((*parts, entry.name))
                        elif entry.is_file(follow_symlinks=False):
                            path = "/".join((*parts, entry.name))
                            if allowed(path):
                                files.append(path)
                                if len(files) >= MAX_FILES:
                                    return sorted(files), True
            except OSError:
                continue  # Directory disappeared or became a symlink during the scan.
            finally:
                os.close(fd)
        return sorted(files), False
    finally:
        os.close(root_fd)


def unit_command(match):
    try:
        executable = Path(shlex.split(match[2])[0].lstrip("-+!@:")).name
    except (ValueError, IndexError):
        executable = "command"
    if not re.fullmatch(r"[A-Za-z0-9_.+-]{1,100}", executable):
        executable = "command"
    return match[1] + "=" + executable + " [launch arguments omitted]"


def excerpt(kind, path, text, start=1, modified=None):
    original = text.splitlines()
    selected = redact(text).splitlines()[start - 1:start - 1 + MAX_LINES]
    lines, size = [], 0
    for number, line in enumerate(selected, start):
        if size + len(line) > MAX_TEXT:
            break
        lines.append({"number": number, "text": line})
        size += len(line)
    return {"kind": kind, "path": path, "startLine": start, "endLine": start + len(lines) - 1,
            "lines": lines, "digest": hashlib.sha256(json.dumps(lines).encode()).hexdigest(),
            "modifiedAt": modified, "truncated": start > 1 or start + len(lines) - 1 < len(original)}


def root_for(options):
    """Explicit per-service mapping wins; optional approved roots permit compose/service subdir discovery."""
    setting = options.get("mapping")
    if setting:
        return Path(setting["root"]).expanduser().resolve(strict=True), setting.get("entrypoints", [])
    roots = [Path(p).expanduser().resolve() for p in options.get("source_roots", [])]
    if not roots:
        return None, []
    if options["kind"] == "docker":
        raw = command(["docker", "inspect", "--format", '{{index .Config.Labels "com.docker.compose.project.working_dir"}}', "--", options["name"]]) or ""
    else:
        prefix = ["systemctl"] + (["--user"] if options["scope"] == "user" else [])
        raw = command(prefix + ["show", "--value", "--property=WorkingDirectory", "--", options["name"]]) or ""
    raw = raw.strip().lstrip("!")
    candidate = Path(raw).resolve() if raw.startswith("/") else None
    if candidate and candidate != Path.home() and candidate.is_dir():
        matches = [root for root in roots if candidate == root or root in candidate.parents]
        if matches:
            return candidate, []
    return None, []


def inspect_evidence(options):
    action = options.get("action", "context")
    if action not in ("context", "tree", "read", "search", "logs"):
        return {"error": "Unknown evidence read"}
    now = time.time()
    result = {"observedAt": now, "entries": [], "warnings": [], "files": [], "available": False}
    try:
        if action in ("context", "logs"):
            if options["kind"] == "docker":
                argv = ["docker", "logs", "--tail", "80", "--timestamps", "--", options["name"]]
            else:
                argv = ["journalctl"] + (["--user"] if options["scope"] == "user" else [])
                argv += ["--no-pager", "--quiet", "--output=short-iso", "--lines=80", "--unit=" + options["name"]]
            logs = command(argv, merge_stderr=options["kind"] == "docker")
            if logs and logs.strip() and logs.strip() != "-- No entries --":
                result["entries"].append(excerpt("logs", "Logs", logs))
            else:
                result["warnings"].append("Recent logs are empty or unavailable with collector permissions")
            if action == "logs":
                return result
            if options["kind"] != "docker":
                prefix = ["systemctl"] + (["--user"] if options["scope"] == "user" else [])
                unit = command(prefix + ["cat", "--no-pager", "--", options["name"]])
                if unit:
                    # Never export launch arguments or environment values.
                    unit = re.sub(r"(?m)^(Exec\w+)=([^\n]*)", unit_command, unit)
                    result["entries"].append(excerpt("unit", "Unit", unit))
        root, entrypoints = root_for(options)
        if not root or root == Path.home() or len(root.parts) < 3 or not root.is_dir():
            result["warnings"].append("Source is not mapped to an approved service repository")
            return result
        result["available"] = True
        result["files"], result["truncated"] = catalog(root)
        result["warnings"].append("Mapped source is a checkout snapshot, not proof of the running build")
        if action == "tree":
            return result
        if action == "context":
            defaults = ["compose.yaml", "docker-compose.yml", "docker-compose.yaml", "deploy/compose.yaml", "README.md", "src/main.ts", "src/index.ts", "main.py", "app.py", "package.json"]
            paths = list(dict.fromkeys(entrypoints + defaults))
            for path in paths:
                if path not in result["files"]:
                    continue
                try:
                    text, modified = read_file(root, path)
                    item = excerpt("source", path, text, modified=modified)
                    # Initial context is compact; tools can expand to full windows.
                    item["lines"] = item["lines"][:60]
                    item["endLine"] = len(item["lines"])
                    item["truncated"] = len(text.splitlines()) > len(item["lines"])
                    result["entries"].append(item)
                except (OSError, ValueError, UnicodeError):
                    continue
                if len([e for e in result["entries"] if e["kind"] == "source"]) >= 3:
                    break
        elif action == "read":
            path = options.get("path", "")
            start = int(options.get("start", 1))
            if not 1 <= start <= 100_000:
                raise ValueError("Invalid source window")
            text, modified = read_file(root, path)
            result["entries"].append(excerpt("source", path, text, start, modified))
        elif action == "search":
            query = options.get("query", "")
            if not isinstance(query, str) or not 2 <= len(query) <= 100:
                raise ValueError("Use a short literal search")
            start = options.get("start", 1)
            if isinstance(start, bool) or not isinstance(start, int) or not 1 <= start <= 200_000:
                raise ValueError("Invalid search offset")
            target = options.get("path", "")
            paths = result["files"]
            if target:
                if not isinstance(target, str):
                    raise ValueError("Invalid search path")
                if allowed(target):
                    paths = [target]
                elif allowed(target.rstrip("/") + "/probe.py"):
                    prefix = target.rstrip("/") + "/"
                    paths = [path for path in paths if path.startswith(prefix)]
                else:
                    raise ValueError("Invalid search path")
            scanned = 0
            for path in paths:
                try:
                    text, modified = read_file(root, path)
                except (OSError, ValueError, UnicodeError):
                    continue
                scanned += len(text)
                if scanned > 1_000_000:
                    result["truncated"] = True
                    break
                last_end = 0
                for number, line in enumerate(redact(text).splitlines(), 1):
                    if number < start or number <= last_end:
                        continue
                    if query.casefold() in line.casefold():
                        item = excerpt("source", path, text, max(1, number - 3), modified)
                        item["lines"] = item["lines"][:12]
                        item["endLine"] = item["startLine"] + len(item["lines"]) - 1
                        item["truncated"] = True
                        result["entries"].append(item)
                        last_end = item["endLine"]
                        if len(result["entries"]) >= 8:
                            break
                if len(result["entries"]) >= 8:
                    result["truncated"] = True
                    break
        return result
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        result["error"] = "Evidence unavailable or outside the source allowlist"
        return result


if __name__ == "__main__":
    print(json.dumps(inspect_evidence(json.loads(base64.b64decode(sys.argv[1])))))
