import collections
import json
import os
import stat
import threading
import time

from . import apps, da, fsutil, paths, proxy, registry, runtime, settings as settings_mod, state, units, validate

MAX_JOB_BYTES = 65536
MAX_PENDING = 20

USER_ACTIONS = (
    "create", "start", "stop", "restart", "enable", "disable",
    "requirements", "env", "logs", "delete", "refresh",
)
ADMIN_ACTIONS = (
    "admin_settings", "python_install", "python_remove", "python_allow",
    "admin_app", "resync", "confirm_uninstall", "admin_refresh",
)

Job = collections.namedtuple("Job", "id action params")


class RateLimiter(object):
    def __init__(self):
        self._hits = collections.defaultdict(collections.deque)
        self._lock = threading.Lock()

    def allow(self, user, limit):
        now = time.monotonic()
        with self._lock:
            hits = self._hits[user]
            while hits and now - hits[0] > 60:
                hits.popleft()
            if len(hits) >= limit:
                return False
            hits.append(now)
            return True


def collect(acct):
    spool = paths.user_spool_dir(acct.name)
    try:
        dfd = fsutil.open_dir_nofollow(spool)
    except (FileNotFoundError, fsutil.UnsafePathError):
        return [], []
    accepted = []
    rejected = []
    try:
        st = os.fstat(dfd)
        if st.st_uid != acct.uid:
            return [], []
        entries = []
        now = time.time()
        for name in os.listdir(dfd):
            try:
                info = os.stat(name, dir_fd=dfd, follow_symlinks=False)
            except FileNotFoundError:
                continue
            if name.endswith(".tmp") and now - info.st_mtime > 600:
                _discard(dfd, name)
                continue
            if not name.endswith(".job"):
                continue
            entries.append((info.st_mtime, name))
        entries.sort()
        for index, (_, name) in enumerate(entries):
            job_id = name[:-4]
            raw = _take(dfd, name, acct.uid)
            if not validate.JOB_ID.match(job_id):
                continue
            if index >= MAX_PENDING:
                rejected.append((job_id, "Too many pending requests"))
                continue
            job = _parse(job_id, raw)
            if job is None:
                rejected.append((job_id, "Malformed request"))
                continue
            accepted.append(job)
    finally:
        os.close(dfd)
    return accepted, rejected


def _take(dfd, name, uid):
    data = None
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=dfd)
    except OSError:
        fd = -1
    if fd >= 0:
        try:
            st = os.fstat(fd)
            if stat.S_ISREG(st.st_mode) and st.st_uid == uid and st.st_size <= MAX_JOB_BYTES:
                data = os.read(fd, MAX_JOB_BYTES + 1)
        finally:
            os.close(fd)
    _discard(dfd, name)
    return data


def _discard(dfd, name):
    try:
        os.unlink(name, dir_fd=dfd)
    except OSError:
        pass


def _parse(job_id, raw):
    if not raw or len(raw) > MAX_JOB_BYTES:
        return None
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    action = payload.get("action")
    params = payload.get("params", {})
    if payload.get("id") != job_id or not isinstance(action, str) or not isinstance(params, dict):
        return None
    if action not in USER_ACTIONS and action not in ADMIN_ACTIONS:
        return None
    return Job(job_id, action, params)


def execute(acct, job):
    conf = settings_mod.load()
    if job.action in ADMIN_ACTIONS:
        if not acct.is_admin:
            raise apps.JobError("This action requires an administrator account")
        return _admin(acct, conf, job)
    return _user(acct, conf, job)


def _user(acct, conf, job):
    p = job.params
    if job.action == "create":
        apps.create(acct, conf, p)
        return "App created and started"
    if job.action == "refresh":
        return "Status refreshed"
    record = apps.load(acct.name, p.get("app", ""))
    lim = da.limits(acct, conf)
    if job.action in ("start", "restart") and not lim["enabled"]:
        raise apps.JobError("Python apps are not enabled for this account")
    if job.action == "start":
        apps.start(acct, record)
        return "Start requested"
    if job.action == "stop":
        apps.stop(acct, record)
        return "Stopped"
    if job.action == "restart":
        apps.restart(acct, record)
        return "Restart requested"
    if job.action == "enable":
        apps.set_autostart(acct, record, True)
        return "Start on boot enabled"
    if job.action == "disable":
        apps.set_autostart(acct, record, False)
        return "Start on boot disabled"
    if job.action == "requirements":
        apps.install_requirements(acct, conf, record)
        return "Requirements installed. Restart the app to load them."
    if job.action == "env":
        apps.set_env(acct, record, p.get("vars", []), validate.boolean(p.get("restart", False)))
        return "Environment saved"
    if job.action == "logs":
        apps.journal(acct, conf, record, p.get("lines", 200))
        return "Log refreshed"
    if job.action == "delete":
        apps.delete(acct, record, validate.boolean(p.get("keep_files", True)))
        return "App deleted"
    raise apps.JobError("Unknown action")


def _target(p):
    user = validate.username(p.get("user", ""))
    acct = da.account(user)
    if acct is None:
        raise apps.JobError("Unknown account %s" % user)
    return acct, apps.load(user, p.get("app", ""))


def _admin(admin, conf, job):
    p = job.params
    if job.action == "admin_refresh":
        return "Status refreshed"
    if job.action == "admin_settings":
        merged = dict(conf)
        for key in ("port_min", "port_max", "rate_limit_per_minute", "journal_max_lines"):
            if key in p:
                merged[key] = p[key]
        if isinstance(p.get("defaults"), dict):
            defaults = dict(conf["defaults"])
            defaults.update({k: v for k, v in p["defaults"].items() if k in defaults})
            merged["defaults"] = defaults
        used = [r.get("port") for r in registry.all_apps() if isinstance(r.get("port"), int)]
        lo = validate.integer(merged["port_min"], "Port range start", 1025, 65000)
        hi = validate.integer(merged["port_max"], "Port range end", 1035, 65535)
        outside = [port for port in used if port < lo or port > hi]
        if outside:
            raise apps.JobError("%d existing apps use ports outside the new range" % len(outside))
        settings_mod.save(merged)
        return "Settings saved"
    if job.action == "python_install":
        version = validate.python_version(p.get("version", ""))
        log = state.reset_log(admin, "python-" + version, "install")
        if not runtime.install(version, log):
            raise apps.JobError("Python %s installation failed, see the log" % version)
        if validate.boolean(p.get("allow", True)) and version not in conf["allowed_pythons"]:
            conf["allowed_pythons"] = conf["allowed_pythons"] + [version]
            settings_mod.save(conf)
        return "Python %s installed" % version
    if job.action == "python_remove":
        version = validate.python_version(p.get("version", ""))
        users = [r for r in registry.all_apps() if r.get("python") == version]
        if users:
            raise apps.JobError("Python %s is used by %d apps" % (version, len(users)))
        log = state.reset_log(admin, "python-" + version, "install")
        if not runtime.uninstall(version, log):
            raise apps.JobError("Python %s removal failed, see the log" % version)
        conf["allowed_pythons"] = [v for v in conf["allowed_pythons"] if v != version]
        settings_mod.save(conf)
        return "Python %s removed" % version
    if job.action == "python_allow":
        version = validate.python_version(p.get("version", ""))
        allow = validate.boolean(p.get("allow", False))
        if allow and not runtime.interpreter(version):
            raise apps.JobError("Python %s is not installed" % version)
        current = [v for v in conf["allowed_pythons"] if v != version]
        if allow:
            current.append(version)
        conf["allowed_pythons"] = current
        settings_mod.save(conf)
        return "Python %s %s" % (version, "offered to users" if allow else "hidden from users")
    if job.action == "admin_app":
        acct, record = _target(p)
        op = p.get("op")
        if op == "stop":
            apps.stop(acct, record)
        elif op == "start":
            apps.start(acct, record)
        elif op == "restart":
            apps.restart(acct, record)
        else:
            raise apps.JobError("Unknown operation")
        return "%s %s/%s" % (op.capitalize(), acct.name, record["name"])
    if job.action == "resync":
        count = resync_all(conf)
        return "Resynced %d apps" % count
    if job.action == "confirm_uninstall":
        fsutil.atomic_write(paths.UNINSTALL_CONFIRM_FILE, "%d\n" % int(time.time()), 0o600)
        return "Plugin removal allowed for the next 60 minutes"
    raise apps.JobError("Unknown action")


def resync_all(conf):
    count = 0
    domains = set()
    for record in registry.all_apps():
        acct = da.account(record["user"])
        if acct is None:
            apps.teardown(record["user"], record)
            continue
        apps.refresh_unit(acct, conf, record)
        if record.get("domain"):
            domains.add((record["user"], record["domain"]))
        count += 1
    units.daemon_reload()
    for user in proxy.proxy_users():
        for domain in proxy.domain_files(user):
            domains.add((user, domain))
    for user, domain in sorted(domains):
        try:
            proxy.sync_domain(user, domain)
        except (fsutil.UnsafePathError, OSError):
            continue
    return count
