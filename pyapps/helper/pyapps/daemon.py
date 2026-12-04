import concurrent.futures
import logging
import os
import signal
import threading
import time
import traceback

from . import apps, da, fsutil, jobs, paths, registry, runtime, settings as settings_mod, state, units, validate

LOG = logging.getLogger("pyappsd")

STATUS_INTERVAL = 10
SYNC_INTERVAL = 60
POLL_INTERVAL = 1.0
WORKERS = 4


class Daemon(object):
    def __init__(self):
        self.stopping = threading.Event()
        self.pool = concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix="job")
        self.busy = set()
        self.busy_lock = threading.Lock()
        self.limiter = jobs.RateLimiter()
        self.spool_mtimes = {}
        self.last_status = 0.0
        self.last_sync = 0.0
        self.jobs_done = 0
        self.jobs_failed = 0
        self.last_error = ""
        self.running_tasks = set()
        self.tasks_lock = threading.Lock()

    def run(self):
        signal.signal(signal.SIGTERM, self._signal)
        signal.signal(signal.SIGINT, self._signal)
        prepare_dirs()
        self._schedule(bootstrap_python)
        while not self.stopping.is_set():
            started = time.monotonic()
            try:
                self.tick()
            except Exception:
                self.last_error = traceback.format_exc(limit=3)
                LOG.error("loop failure: %s", self.last_error)
            elapsed = time.monotonic() - started
            self.stopping.wait(max(0.1, POLL_INTERVAL - elapsed))
        self.pool.shutdown(wait=True)

    def _signal(self, signum, frame):
        self.stopping.set()

    def _guard(self, func, *args):
        try:
            func(*args)
        except Exception:
            self.last_error = traceback.format_exc(limit=3)
            LOG.error("background task failed: %s", self.last_error)
        finally:
            with self.tasks_lock:
                self.running_tasks.discard(func.__name__)

    def _schedule(self, func):
        with self.tasks_lock:
            if func.__name__ in self.running_tasks:
                return
            self.running_tasks.add(func.__name__)
        self.pool.submit(self._guard, func)

    def tick(self):
        now = time.monotonic()
        self.scan_spool()
        if now - self.last_sync >= SYNC_INTERVAL:
            self.last_sync = now
            self._schedule(sync_accounts)
        if now - self.last_status >= STATUS_INTERVAL:
            self.last_status = now
            self._schedule(publish_status)
        with self.busy_lock:
            busy = len(self.busy)
        state.write_heartbeat({
            "busy_users": busy,
            "jobs_done": self.jobs_done,
            "jobs_failed": self.jobs_failed,
            "last_error": self.last_error[-500:],
        })

    def scan_spool(self):
        try:
            entries = list(os.scandir(paths.SPOOL_DIR))
        except FileNotFoundError:
            return
        for entry in entries:
            if not validate.USERNAME.match(entry.name):
                continue
            try:
                if entry.is_symlink() or not entry.is_dir(follow_symlinks=False):
                    continue
                mtime = entry.stat(follow_symlinks=False).st_mtime_ns
            except OSError:
                continue
            with self.busy_lock:
                if entry.name in self.busy:
                    continue
            if self.spool_mtimes.get(entry.name) == mtime:
                continue
            self.spool_mtimes[entry.name] = mtime
            acct = da.account(entry.name)
            if acct is None:
                continue
            accepted, rejected = jobs.collect(acct)
            if not accepted and not rejected:
                continue
            for job_id, reason in rejected:
                state.record_job(acct, job_id, "unknown", "", "failed", reason)
            conf = settings_mod.load()
            runnable = []
            for job in accepted:
                if not self.limiter.allow(acct.name, conf["rate_limit_per_minute"]):
                    state.record_job(acct, job.id, job.action, _app_of(job), "failed", "Rate limit exceeded, try again in a minute")
                    continue
                state.record_job(acct, job.id, job.action, _app_of(job), "queued")
                runnable.append(job)
            if runnable:
                with self.busy_lock:
                    self.busy.add(acct.name)
                self.pool.submit(self.process, acct.name, runnable)

    def process(self, user, batch):
        try:
            for job in batch:
                acct = da.account(user)
                if acct is None:
                    return
                state.record_job(acct, job.id, job.action, _app_of(job), "running")
                try:
                    message = jobs.execute(acct, job)
                    state.record_job(acct, job.id, job.action, _app_of(job), "done", message or "")
                    self.jobs_done += 1
                except (apps.JobError, validate.ValidationError, fsutil.UnsafePathError) as exc:
                    state.record_job(acct, job.id, job.action, _app_of(job), "failed", str(exc))
                    self.jobs_failed += 1
                except Exception as exc:
                    LOG.error("job %s for %s failed: %s", job.id, user, traceback.format_exc(limit=5))
                    state.record_job(acct, job.id, job.action, _app_of(job), "failed", "Internal error: %s" % str(exc)[:300])
                    self.jobs_failed += 1
                try:
                    state.write_apps(acct)
                    if acct.is_admin:
                        state.write_admin(settings_mod.load(), [acct])
                except Exception:
                    LOG.error("state refresh failed for %s", user)
        finally:
            with self.busy_lock:
                self.busy.discard(user)
            self.spool_mtimes.pop(user, None)


def _app_of(job):
    for key in ("app", "name", "version"):
        value = job.params.get(key)
        if isinstance(value, str) and len(value) <= 64:
            return value
    return ""


def prepare_dirs():
    fsutil.ensure_dir(paths.VAR_DIR, 0o711)
    fsutil.ensure_dir(paths.STATE_DIR, 0o711)
    fsutil.ensure_dir(paths.APPS_DIR, 0o700)
    fsutil.ensure_dir(paths.ENV_DIR, 0o711)
    fsutil.ensure_dir(paths.SPOOL_DIR, 0o711)
    fsutil.ensure_dir("/etc/pyapps", 0o755)
    fsutil.ensure_dir(paths.PROXY_DIR, 0o755)
    if not os.path.exists(paths.SETTINGS_FILE):
        settings_mod.save(settings_mod.DEFAULTS)


def bootstrap_python():
    conf = settings_mod.load()
    version = conf.get("bootstrap_python")
    if not version or not os.path.isfile(paths.UV_BIN):
        return
    if not runtime.installed():
        log = "/var/log/pyapps-python-install.log"
        if not runtime.install(version, log):
            LOG.error("bootstrap install of Python %s failed, see %s", version, log)
            return
    if not conf["allowed_pythons"]:
        conf["allowed_pythons"] = [v["version"] for v in runtime.installed()]
    conf["bootstrap_python"] = ""
    settings_mod.save(conf)


def publish_status():
    conf = settings_mod.load()
    admins = []
    for user in set(registry.users_with_apps()) | set(_admin_names()):
        acct = da.account(user)
        if acct is None:
            continue
        state.ensure_user_dirs(acct)
        if registry.user_apps(user):
            state.write_apps(acct)
        if acct.is_admin:
            admins.append(acct)
    state.write_admin(conf, admins)


_ADMINS = []


def _admin_names():
    if not _ADMINS:
        _ADMINS.extend(_scan_admins())
    return list(_ADMINS)


def _scan_admins():
    names = []
    for user in da.all_usernames():
        conf = fsutil.read_kv(os.path.join(paths.da_user_dir(user), "user.conf"))
        if conf.get("usertype") == "admin":
            names.append(user)
    return names


def sync_accounts():
    conf = settings_mod.load()
    known = set(da.all_usernames())
    _ADMINS[:] = _scan_admins()
    for user in registry.users_with_apps():
        if user not in known or da.account(user) is None:
            LOG.info("removing apps of deleted account %s", user)
            apps.teardown_user(user)
    reload_needed = False
    for user in sorted(known):
        acct = da.account(user)
        if acct is None:
            continue
        lim = da.limits(acct, conf)
        records = registry.user_apps(user)
        if not (lim["enabled"] or records or acct.is_admin):
            continue
        state.ensure_user_dirs(acct)
        state.write_context(acct, conf)
        if not os.path.exists(os.path.join(paths.user_state_dir(user), "jobs.json")):
            state.write_user_file(acct, "jobs.json", {"jobs": [], "updated": int(time.time())})
        for record in records:
            if apps.refresh_unit(acct, conf, record):
                reload_needed = True
        if acct.suspended and records:
            status = units.status(records)
            if any(v.get("status") in ("running", "starting") for v in status.values()):
                apps.suspend_user(user)
        if records:
            state.write_apps(acct)
        else:
            state.write_user_file(acct, "apps.json", {"apps": [], "updated": int(time.time())})
    if reload_needed:
        units.daemon_reload()
    with registry.locked():
        registry.reconcile_ports()


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    Daemon().run()
    return 0
