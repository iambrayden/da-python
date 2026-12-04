import os
import time

from . import da, fsutil, paths, proxy, registry, runtime, state, units, validate


class JobError(Exception):
    pass


WSGI_STARTER = '''def {callable}(environ, start_response):
    body = b"Your pyapps WSGI app is running. Upload your code and restart the app.\\n"
    start_response("200 OK", [("Content-Type", "text/plain; charset=utf-8"), ("Content-Length", str(len(body)))])
    return [body]
'''

ASGI_STARTER = '''async def {callable}(scope, receive, send):
    if scope["type"] != "http":
        return
    body = b"Your pyapps ASGI app is running. Upload your code and restart the app.\\n"
    await send({{"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"text/plain; charset=utf-8")]}})
    await send({{"type": "http.response.body", "body": body}})
'''


def load(user, name):
    name = validate.app_name(name)
    record = registry.get(user, name)
    if record is None:
        raise JobError("App %s does not exist" % name)
    return record


def _ensure_ready(record):
    if record.get("phase", "ready") != "ready":
        raise JobError("App is not ready (%s)" % record.get("phase"))


def create(acct, conf, params):
    lim = da.limits(acct, conf)
    if not lim["enabled"]:
        raise JobError("Python apps are not enabled for this account")
    if acct.suspended:
        raise JobError("Account is suspended")
    name = validate.app_name(params.get("name", ""))
    domain = validate.domain(params.get("domain", ""))
    sub = validate.subpath(params.get("path", ""))
    version = validate.python_version(params.get("python", ""))
    kind = validate.app_type(params.get("type", ""))
    entry = validate.entrypoint(params.get("entrypoint", ""))
    workers = validate.integer(params.get("workers", 1), "Workers", 1, lim["max_workers"])
    if not acct.owns_domain(domain):
        raise JobError("Domain %s does not belong to this account" % domain)
    if version not in conf["allowed_pythons"]:
        raise JobError("Python %s is not offered on this server" % version)
    interpreter = runtime.interpreter(version)
    if not interpreter:
        raise JobError("Python %s is not installed" % version)
    with registry.locked():
        existing = registry.user_apps(acct.name)
        if len(existing) >= lim["max_apps"]:
            raise JobError("App limit reached (%d)" % lim["max_apps"])
        if registry.get(acct.name, name):
            raise JobError("An app named %s already exists" % name)
        for other in registry.apps_on_domain(domain):
            if other.get("path", "") == sub:
                raise JobError("%s%s is already used by app %s" % (domain, sub or "/", other["name"]))
        port = registry.allocate_port(acct.name, name, conf)
        record = {
            "user": acct.name,
            "name": name,
            "domain": domain,
            "path": sub,
            "python": version,
            "interpreter": interpreter,
            "type": kind,
            "entrypoint": entry,
            "workers": workers,
            "port": port,
            "autostart": True,
            "phase": "creating",
            "error": "",
            "created": int(time.time()),
        }
        registry.save(record)
    state.write_apps(acct)
    try:
        provision(acct, conf, record, lim)
    except Exception as exc:
        with registry.locked():
            current = registry.get(acct.name, name) or record
            current["phase"] = "error"
            current["error"] = str(exc)[:500]
            registry.save(current)
        raise
    return record


def _scaffold(dir_fd, record, acct):
    module, _, func = record["entrypoint"].partition(":")
    if "." in module:
        return
    if fsutil.regular_file_in(dir_fd, module + ".py"):
        return
    try:
        os.stat(module, dir_fd=dir_fd, follow_symlinks=False)
        return
    except FileNotFoundError:
        pass
    template = ASGI_STARTER if record["type"] == "asgi" else WSGI_STARTER
    fsutil.create_file_in(dir_fd, module + ".py", template.format(callable=func), acct.uid, acct.gid, 0o640)


def ensure_env_file(acct, app):
    fsutil.ensure_dir(paths.ENV_DIR, 0o711)
    fsutil.ensure_dir(os.path.join(paths.ENV_DIR, acct.name), 0o700)
    path = paths.env_file(acct.name, app)
    if os.path.islink(path):
        os.unlink(path)
    if not os.path.exists(path):
        fsutil.atomic_write(path, "", 0o600, acct.uid, acct.gid)
    return path


def provision(acct, conf, record, lim):
    name = record["name"]
    root = paths.app_root(acct.home, name)
    fd = fsutil.user_dir_chain(acct.home, ["pyapps", name], acct.uid, acct.gid, create=True, mode=0o750)
    try:
        _scaffold(fd, record, acct)
    finally:
        os.close(fd)
    fsutil.verify_user_path(acct.home, root)
    log = state.reset_log(acct, name, "install")
    if not os.path.exists(os.path.join(root, ".venv", "bin", "python")):
        ok = runtime.run_as_user(acct, root, [root], [paths.UV_BIN, "venv", "--seed", "--python", record["interpreter"], ".venv"], log, lim)
        if not ok:
            raise JobError("Creating the virtual environment failed, see the install log")
    packages = ["gunicorn"]
    if record["type"] == "asgi":
        packages.append("uvicorn-worker")
    ok = runtime.run_as_user(acct, root, [root], [paths.UV_BIN, "pip", "install", "--python", os.path.join(root, ".venv", "bin", "python")] + packages, log, lim)
    if not ok:
        raise JobError("Installing the app server failed, see the install log")
    ensure_env_file(acct, name)
    units.write(record, acct, lim)
    units.daemon_reload()
    with registry.locked():
        record["phase"] = "ready"
        record["error"] = ""
        registry.save(record)
    proxy.sync_domain(acct.name, record["domain"])
    units.enable(acct.name, name)
    units.reset_failed(acct.name, name)
    units.start(acct.name, name)


def start(acct, record):
    _ensure_ready(record)
    if acct.suspended:
        raise JobError("Account is suspended")
    units.reset_failed(record["user"], record["name"])
    units.start(record["user"], record["name"])


def stop(acct, record):
    _ensure_ready(record)
    units.stop(record["user"], record["name"])


def restart(acct, record):
    _ensure_ready(record)
    if acct.suspended:
        raise JobError("Account is suspended")
    units.reset_failed(record["user"], record["name"])
    units.restart(record["user"], record["name"])


def set_autostart(acct, record, value):
    _ensure_ready(record)
    if value and not acct.suspended:
        units.enable(record["user"], record["name"])
    else:
        units.disable(record["user"], record["name"])
    with registry.locked():
        current = registry.get(record["user"], record["name"]) or record
        current["autostart"] = bool(value)
        registry.save(current)


def install_requirements(acct, conf, record):
    _ensure_ready(record)
    lim = da.limits(acct, conf)
    root = paths.app_root(acct.home, record["name"])
    fd = fsutil.user_dir_chain(acct.home, ["pyapps", record["name"]], acct.uid, acct.gid)
    try:
        if not fsutil.regular_file_in(fd, "requirements.txt"):
            raise JobError("requirements.txt was not found in the app root")
    finally:
        os.close(fd)
    target = os.path.join(root, "requirements.txt")
    fsutil.verify_user_path(acct.home, target)
    log = state.reset_log(acct, record["name"], "install")
    argv = [paths.UV_BIN, "pip", "install", "--python", os.path.join(root, ".venv", "bin", "python"), "-r", target]
    if not runtime.run_as_user(acct, root, [root], argv, log, lim):
        raise JobError("Installing requirements failed, see the install log")


def _env_escape(value):
    out = []
    for ch in value:
        if ch in '\\"$`':
            out.append("\\")
        out.append(ch)
    return "".join(out)


def set_env(acct, record, items, restart_after):
    pairs = validate.env_vars(items)
    path = ensure_env_file(acct, record["name"])
    content = "".join('%s="%s"\n' % (k, _env_escape(v)) for k, v in pairs)
    fsutil.atomic_write(path, content, 0o600, acct.uid, acct.gid)
    state.write_env_view(acct, record["name"], pairs)
    if restart_after and record.get("phase", "ready") == "ready" and not acct.suspended:
        units.restart(record["user"], record["name"])


def read_env(user, app):
    pairs = []
    try:
        with open(paths.env_file(user, app), "r", encoding="utf-8") as handle:
            for line in handle:
                line = line.rstrip("\n")
                key, sep, raw = line.partition("=")
                if not sep or not validate.ENV_KEY.match(key):
                    continue
                if raw.startswith('"') and raw.endswith('"') and len(raw) >= 2:
                    raw = raw[1:-1]
                    out = []
                    i = 0
                    while i < len(raw):
                        if raw[i] == "\\" and i + 1 < len(raw):
                            out.append(raw[i + 1])
                            i += 2
                            continue
                        out.append(raw[i])
                        i += 1
                    raw = "".join(out)
                pairs.append((key, raw))
    except FileNotFoundError:
        pass
    return pairs


def journal(acct, conf, record, lines):
    lines = validate.integer(lines, "Lines", 10, conf["journal_max_lines"])
    units.journal(record["user"], record["name"], lines, state.log_path(acct, record["name"], "journal"), acct.gid)


def teardown(user, record):
    app = record["name"]
    try:
        units.stop(user, app)
    except Exception:
        pass
    units.disable(user, app)
    units.remove(user, app)
    units.reset_failed(user, app)
    with registry.locked():
        registry.delete(user, app)
        registry.release_port(user, app)
    fsutil.remove(paths.env_file(user, app))
    if record.get("domain"):
        try:
            proxy.sync_domain(user, record["domain"])
        except fsutil.UnsafePathError:
            pass


def delete(acct, record, keep_files):
    teardown(acct.name, record)
    units.daemon_reload()
    state.remove_app_state(acct, record["name"])
    if keep_files:
        return
    base = os.path.join(acct.home, "pyapps")
    root = paths.app_root(acct.home, record["name"])
    if not os.path.lexists(root):
        return
    fsutil.verify_user_path(acct.home, base)
    log = os.path.join(paths.user_state_dir(acct.name), "logs", "delete.log")
    lim = {"memory_max": "512M", "cpu_quota": "100%", "tasks_max": 64}
    ok = runtime.run_as_user(acct, base, [base], ["/usr/bin/rm", "-rf", "--one-file-system", "--", root], log, lim, timeout=900)
    fsutil.remove(log)
    if not ok:
        raise JobError("App removed, but its files could not be deleted")


def refresh_unit(acct, conf, record):
    if record.get("phase", "ready") != "ready":
        return False
    return units.write(record, acct, da.limits(acct, conf))


def suspend_user(user):
    changed = False
    status = units.status(registry.user_apps(user))
    for record in registry.user_apps(user):
        if record.get("phase", "ready") != "ready":
            continue
        info = status.get((user, record["name"]), {})
        with registry.locked():
            record["resume"] = info.get("status") in ("running", "starting")
            registry.save(record)
        try:
            units.stop(user, record["name"])
        except Exception:
            pass
        units.disable(user, record["name"])
        changed = True
    return changed


def unsuspend_user(user):
    for record in registry.user_apps(user):
        if record.get("phase", "ready") != "ready":
            continue
        if record.get("autostart"):
            try:
                units.enable(user, record["name"])
            except Exception:
                pass
        if record.get("resume") or record.get("autostart"):
            try:
                units.reset_failed(user, record["name"])
                units.start(user, record["name"])
            except Exception:
                pass
        with registry.locked():
            record.pop("resume", None)
            registry.save(record)


def teardown_user(user):
    for record in registry.user_apps(user):
        teardown(user, record)
    units.daemon_reload()
    for domain in proxy.domain_files(user):
        try:
            proxy.sync_domain(user, domain)
        except fsutil.UnsafePathError:
            pass
    try:
        os.rmdir(os.path.join(paths.ENV_DIR, user))
    except OSError:
        pass
    state.remove_user_state(user)


def teardown_domain(user, domain):
    found = False
    for record in registry.user_apps(user):
        if record.get("domain") == domain:
            teardown(user, record)
            found = True
    if found:
        units.daemon_reload()
    proxy.sync_domain(user, domain)
    return found


def rename_domain(user, old, new):
    moved = False
    with registry.locked():
        for record in registry.user_apps(user):
            if record.get("domain") == old:
                record["domain"] = new
                registry.save(record)
                moved = True
    if not moved:
        return False
    for kind in proxy.KINDS:
        stale = proxy.include_block(user, old, kind)
        path = os.path.join(paths.da_user_dir(user), "domains", "%s.%s" % (new, proxy.CUST_SUFFIX[kind]))
        lines = proxy.read_lines(path)
        if lines is not None:
            cleaned = proxy.strip_block(lines, stale)
            if cleaned != lines:
                proxy.write_cust(path, cleaned)
    proxy.sync_domain(user, old, queue=False)
    proxy.sync_domain(user, new)
    return True
