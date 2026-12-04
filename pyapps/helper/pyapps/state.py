import os
import shutil
import threading
import time

from . import da, fsutil, paths, registry, runtime, units, validate

MAX_JOBS_KEPT = 40
_jobs_lock = threading.Lock()


def ensure_user_dirs(acct):
    fsutil.ensure_dir(paths.VAR_DIR, 0o711)
    fsutil.ensure_dir(paths.STATE_DIR, 0o711)
    base = fsutil.ensure_dir(paths.user_state_dir(acct.name), 0o750, 0, acct.gid)
    fsutil.ensure_dir(os.path.join(base, "logs"), 0o750, 0, acct.gid)
    fsutil.ensure_dir(os.path.join(base, "env"), 0o750, 0, acct.gid)
    fsutil.ensure_dir(paths.SPOOL_DIR, 0o711)
    spool = paths.user_spool_dir(acct.name)
    try:
        st = os.lstat(spool)
        if os.path.islink(spool) or not os.path.isdir(spool):
            os.unlink(spool)
            raise FileNotFoundError
        if st.st_uid != acct.uid or (st.st_mode & 0o777) != 0o700:
            os.chown(spool, acct.uid, acct.gid, follow_symlinks=False)
            os.chmod(spool, 0o700)
    except FileNotFoundError:
        os.mkdir(spool, 0o700)
        os.chown(spool, acct.uid, acct.gid, follow_symlinks=False)
        os.chmod(spool, 0o700)
    return base


def write_user_file(acct, name, payload):
    path = os.path.join(paths.user_state_dir(acct.name), name)
    fsutil.write_json(path, payload, 0o640, 0, acct.gid)


def log_path(acct, app, kind):
    return os.path.join(paths.user_state_dir(acct.name), "logs", "%s.%s.log" % (app, kind))


def reset_log(acct, app, kind):
    path = log_path(acct, app, kind)
    fsutil.atomic_write(path, "", 0o640, 0, acct.gid)
    return path


def env_view_path(acct, app):
    return os.path.join(paths.user_state_dir(acct.name), "env", app + ".json")


def write_context(acct, conf):
    limits = da.limits(acct, conf)
    installed = {p["version"]: p for p in runtime.installed()}
    pythons = [v for v in conf["allowed_pythons"] if v in installed]
    payload = {
        "user": acct.name,
        "enabled": limits["enabled"],
        "suspended": acct.suspended,
        "limits": limits,
        "domains": acct.domains(),
        "pythons": [{"version": v, "full": installed[v]["full"]} for v in pythons],
        "rate_limit_per_minute": conf["rate_limit_per_minute"],
        "journal_max_lines": conf["journal_max_lines"],
    }
    path = os.path.join(paths.user_state_dir(acct.name), "context.json")
    current = fsutil.read_json(path, {}) or {}
    current.pop("updated", None)
    if current != payload:
        payload["updated"] = int(time.time())
        write_user_file(acct, "context.json", payload)
    return payload


def app_view(record, info):
    return {
        "name": record["name"],
        "domain": record.get("domain", ""),
        "path": record.get("path", ""),
        "url": "https://%s%s/" % (record.get("domain", ""), record.get("path", "")),
        "python": record.get("python", ""),
        "type": record.get("type", ""),
        "entrypoint": record.get("entrypoint", ""),
        "workers": record.get("workers", 1),
        "port": record.get("port"),
        "phase": record.get("phase", "ready"),
        "error": record.get("error", ""),
        "status": info.get("status", "unknown") if record.get("phase", "ready") == "ready" else record.get("phase"),
        "enabled": info.get("enabled", False),
        "uptime": info.get("uptime"),
        "restarts": info.get("restarts", 0),
        "created": record.get("created", 0),
    }


def write_apps(acct):
    records = registry.user_apps(acct.name)
    info = units.status([r for r in records if r.get("phase", "ready") == "ready"])
    views = [app_view(r, info.get((r["user"], r["name"]), {})) for r in records]
    write_user_file(acct, "apps.json", {"apps": views, "updated": int(time.time())})
    return views


def record_job(acct, job_id, action, app, status, message=""):
    with _jobs_lock:
        path = os.path.join(paths.user_state_dir(acct.name), "jobs.json")
        data = fsutil.read_json(path, {}) or {}
        jobs = [j for j in data.get("jobs", []) if isinstance(j, dict) and j.get("id") != job_id]
        jobs.insert(0, {
            "id": job_id,
            "action": action,
            "app": app,
            "status": status,
            "message": message[:2000],
            "time": int(time.time()),
        })
        write_user_file(acct, "jobs.json", {"jobs": jobs[:MAX_JOBS_KEPT], "updated": int(time.time())})


def write_heartbeat(extra):
    payload = dict(extra)
    payload["time"] = int(time.time())
    payload["pid"] = os.getpid()
    fsutil.write_json(paths.HEARTBEAT_FILE, payload, 0o644)


def admin_payload(conf):
    records = registry.all_apps()
    info = units.status([r for r in records if r.get("phase", "ready") == "ready"])
    apps = []
    for r in records:
        view = app_view(r, info.get((r["user"], r["name"]), {}))
        view["user"] = r["user"]
        apps.append(view)
    heartbeat = fsutil.read_json(paths.HEARTBEAT_FILE, {}) or {}
    usage = {}
    for r in records:
        if r.get("python"):
            usage[r["python"]] = usage.get(r["python"], 0) + 1
    pythons = []
    for item in runtime.installed():
        pythons.append({
            "version": item["version"],
            "full": item["full"],
            "allowed": item["version"] in conf["allowed_pythons"],
            "apps": usage.get(item["version"], 0),
        })
    return {
        "settings": conf,
        "apps": apps,
        "pythons": pythons,
        "health": {
            "heartbeat": heartbeat,
            "uv": runtime.uv_version(),
            "webserver": da.webserver(),
            "distro": da.distro(),
            "ports_used": len(registry.load_ports()),
            "ports_total": conf["port_max"] - conf["port_min"] + 1,
        },
        "updated": int(time.time()),
    }


def write_admin(conf, admins):
    if not admins:
        return
    payload = admin_payload(conf)
    for acct in admins:
        ensure_user_dirs(acct)
        write_user_file(acct, "admin.json", payload)


def write_env_view(acct, app, pairs):
    path = env_view_path(acct, app)
    fsutil.write_json(path, {"vars": [{"key": k, "value": v} for k, v in pairs]}, 0o640, 0, acct.gid)


def remove_app_state(acct, app):
    for path in (
        env_view_path(acct, app),
        log_path(acct, app, "install"),
        log_path(acct, app, "journal"),
    ):
        fsutil.remove(path)


def remove_user_state(user):
    validate.username(user)
    for base in (paths.user_state_dir(user), paths.user_spool_dir(user)):
        _remove_tree(base)


def _remove_tree(base):
    if os.path.islink(base) or not os.path.isdir(base):
        return
    shutil.rmtree(base, ignore_errors=True)
