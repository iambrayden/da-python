import contextlib
import fcntl
import os
import socket
import threading

from . import fsutil, paths, validate

_thread_lock = threading.RLock()
_depth = threading.local()


@contextlib.contextmanager
def locked():
    with _thread_lock:
        level = getattr(_depth, "level", 0)
        if level:
            _depth.level = level + 1
            try:
                yield
            finally:
                _depth.level -= 1
            return
        fd = os.open(paths.LOCK_FILE, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            _depth.level = 1
            try:
                yield
            finally:
                _depth.level = 0
                fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def get(user, app):
    record = fsutil.read_json(paths.app_record(user, app))
    if not isinstance(record, dict) or record.get("user") != user or record.get("name") != app:
        return None
    return record


def save(record):
    user = validate.username(record["user"])
    validate.app_name(record["name"])
    fsutil.ensure_dir(paths.APPS_DIR, 0o700)
    fsutil.ensure_dir(os.path.join(paths.APPS_DIR, user), 0o700)
    fsutil.write_json(paths.app_record(user, record["name"]), record, 0o600)


def delete(user, app):
    fsutil.remove(paths.app_record(user, app))
    try:
        os.rmdir(os.path.join(paths.APPS_DIR, user))
    except OSError:
        pass


def user_apps(user):
    directory = os.path.join(paths.APPS_DIR, user)
    try:
        names = sorted(os.listdir(directory))
    except FileNotFoundError:
        return []
    found = []
    for entry in names:
        if not entry.endswith(".json"):
            continue
        name = entry[:-5]
        if not validate.APP_NAME.match(name):
            continue
        record = get(user, name)
        if record:
            found.append(record)
    return found


def users_with_apps():
    try:
        entries = os.listdir(paths.APPS_DIR)
    except FileNotFoundError:
        return []
    return sorted(e for e in entries if validate.USERNAME.match(e))


def all_apps():
    result = []
    for user in users_with_apps():
        result.extend(user_apps(user))
    return result


def apps_on_domain(domain):
    return [a for a in all_apps() if a.get("domain") == domain]


def load_ports():
    data = fsutil.read_json(paths.PORTS_FILE, {}) or {}
    return {str(k): v for k, v in data.items() if str(k).isdigit()}


def save_ports(ports):
    fsutil.write_json(paths.PORTS_FILE, ports, 0o600)


def _port_free(port):
    for family, address in ((socket.AF_INET, "127.0.0.1"),):
        sock = socket.socket(family, socket.SOCK_STREAM)
        try:
            sock.bind((address, port))
        except OSError:
            return False
        finally:
            sock.close()
    return True


def allocate_port(user, app, settings):
    owner = "%s/%s" % (user, app)
    ports = load_ports()
    for port, holder in ports.items():
        if holder == owner:
            return int(port)
    for port in range(settings["port_min"], settings["port_max"] + 1):
        if str(port) in ports:
            continue
        if not _port_free(port):
            continue
        ports[str(port)] = owner
        save_ports(ports)
        return port
    raise RuntimeError("No free ports left in the configured range")


def release_port(user, app):
    owner = "%s/%s" % (user, app)
    ports = load_ports()
    changed = {k: v for k, v in ports.items() if v != owner}
    if len(changed) != len(ports):
        save_ports(changed)


def reconcile_ports():
    ports = load_ports()
    wanted = {}
    for record in all_apps():
        port = record.get("port")
        if isinstance(port, int):
            wanted[str(port)] = "%s/%s" % (record["user"], record["name"])
    if wanted != ports:
        save_ports(wanted)
