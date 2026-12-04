import os
import subprocess
import time

from . import fsutil, paths, validate

STATUS_MAP = {
    "active": "running",
    "reloading": "running",
    "activating": "starting",
    "deactivating": "stopping",
    "failed": "failed",
    "inactive": "stopped",
}

UNIT_TEMPLATE = """[Unit]
Description=Python app {app} for {user}
After=network-online.target
Wants=network-online.target
StartLimitIntervalSec=120
StartLimitBurst=5

[Service]
Type=simple
User={user}
Group={gid}
WorkingDirectory={root}
Environment=PYTHONUNBUFFERED=1
Environment=HOME={root}
Environment=PYAPPS_APP={app}
Environment=PYAPPS_PORT={port}
Environment=PYAPPS_ROOT_PATH={subpath}
{script_name}EnvironmentFile=-{envfile}
ExecStart={root}/.venv/bin/gunicorn --bind 127.0.0.1:{port} --workers {workers} --chdir {root} --access-logfile - --error-logfile - --forwarded-allow-ips 127.0.0.1 --graceful-timeout 15{worker_class} {entrypoint}
Restart=on-failure
RestartSec=3
KillMode=mixed
TimeoutStopSec=20
Slice={slice}
MemoryMax={memory_max}
CPUQuota={cpu_quota}
TasksMax={tasks_max}
ProtectSystem=strict
ProtectHome=read-only
ReadWritePaths={root}
PrivateTmp=yes
PrivateDevices=yes
NoNewPrivileges=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectKernelLogs=yes
ProtectControlGroups=yes
ProtectClock=yes
ProtectHostname=yes
RestrictSUIDSGID=yes
RestrictRealtime=yes
RestrictNamespaces=yes
LockPersonality=yes
CapabilityBoundingSet=
AmbientCapabilities=
SystemCallArchitectures=native
RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6
UMask=0027

[Install]
WantedBy=multi-user.target
"""


def render(record, acct, limits):
    user = validate.username(record["user"])
    app = validate.app_name(record["name"])
    entry = validate.entrypoint(record["entrypoint"])
    subpath = validate.subpath(record.get("path", ""))
    kind = validate.app_type(record["type"])
    workers = validate.integer(record["workers"], "workers", 1, 64)
    port = validate.integer(record["port"], "port", 1025, 65535)
    root = paths.app_root(acct.home, app)
    if any(ch in root for ch in " \t\n\"'\\%$;"):
        raise validate.ValidationError("Home directory path contains unsupported characters")
    return UNIT_TEMPLATE.format(
        app=app,
        user=user,
        gid=int(acct.gid),
        root=root,
        port=port,
        subpath=subpath,
        script_name=("Environment=SCRIPT_NAME=%s\n" % subpath) if subpath and kind == "wsgi" else "",
        envfile=paths.env_file(user, app),
        workers=workers,
        worker_class=" --worker-class uvicorn_worker.UvicornWorker" if kind == "asgi" else "",
        entrypoint=entry,
        slice=paths.SLICE_NAME,
        memory_max=validate.memory(limits["memory_max"]),
        cpu_quota=validate.cpu_quota(limits["cpu_quota"]),
        tasks_max=validate.integer(limits["tasks_max"], "tasks", 16, 65535),
    )


def write(record, acct, limits):
    content = render(record, acct, limits)
    path = paths.unit_path(record["user"], record["name"])
    try:
        with open(path, "r", encoding="utf-8") as handle:
            if handle.read() == content:
                return False
    except FileNotFoundError:
        pass
    fsutil.atomic_write(path, content, 0o644)
    return True


def remove(user, app):
    return fsutil.remove(paths.unit_path(user, app))


def systemctl(*args, check=False, timeout=60):
    argv = [paths.SYSTEMCTL] + list(args)
    proc = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)
    if check and proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout or "systemctl failed").strip()[:500])
    return proc


def daemon_reload():
    systemctl("daemon-reload", check=True)


def start(user, app):
    systemctl("start", "--no-block", paths.unit_name(user, app), check=True)


def stop(user, app):
    systemctl("stop", paths.unit_name(user, app), check=True)


def restart(user, app):
    systemctl("restart", "--no-block", paths.unit_name(user, app), check=True)


def enable(user, app):
    systemctl("enable", paths.unit_name(user, app), check=True)


def disable(user, app):
    systemctl("disable", paths.unit_name(user, app))


def reset_failed(user, app):
    systemctl("reset-failed", paths.unit_name(user, app))


def status(records):
    if not records:
        return {}
    names = [paths.unit_name(r["user"], r["name"]) for r in records]
    proc = systemctl(
        "show",
        "--timestamp=unix",
        "-p", "Id,ActiveState,SubState,ActiveEnterTimestamp,UnitFileState,LoadState,NRestarts",
        *names
    )
    blocks = {}
    current = {}
    for line in proc.stdout.splitlines() + [""]:
        if not line.strip():
            if current.get("Id"):
                blocks[current["Id"]] = current
            current = {}
            continue
        key, _, value = line.partition("=")
        current[key] = value
    now = time.time()
    result = {}
    for record, name in zip(records, names):
        info = blocks.get(name, {})
        active = info.get("ActiveState", "inactive")
        state = STATUS_MAP.get(active, active or "unknown")
        if info.get("LoadState") == "not-found":
            state = "missing"
        since = info.get("ActiveEnterTimestamp", "")
        uptime = None
        if state == "running" and since.startswith("@"):
            try:
                uptime = max(0, int(now - float(since[1:])))
            except ValueError:
                uptime = None
        result[(record["user"], record["name"])] = {
            "status": state,
            "substate": info.get("SubState", ""),
            "enabled": info.get("UnitFileState", "") == "enabled",
            "uptime": uptime,
            "restarts": int(info["NRestarts"]) if info.get("NRestarts", "").isdigit() else 0,
        }
    return result


def journal(user, app, lines, out_path, gid):
    argv = [paths.JOURNALCTL, "-u", paths.unit_name(user, app), "-n", str(int(lines)), "--no-pager", "-o", "short-iso", "--no-hostname"]
    proc = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
    data = proc.stdout.decode("utf-8", errors="replace")
    if not data.strip():
        data = "No log entries yet.\n"
    fsutil.atomic_write(out_path, data, 0o640, 0, gid)


def exists(user, app):
    return os.path.exists(paths.unit_path(user, app))
