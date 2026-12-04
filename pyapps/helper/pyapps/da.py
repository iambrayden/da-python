import os
import pwd
import re

from . import fsutil, paths, validate

WEBSERVERS = ("apache", "nginx", "nginx_apache", "openlitespeed", "litespeed")


class Account(object):
    def __init__(self, name, conf, pw):
        self.name = name
        self.conf = conf
        self.uid = pw.pw_uid
        self.gid = pw.pw_gid
        self.home = pw.pw_dir

    @property
    def usertype(self):
        return self.conf.get("usertype", "user")

    @property
    def is_admin(self):
        return self.usertype == "admin"

    @property
    def suspended(self):
        return self.conf.get("suspended", "no") == "yes"

    def domains(self):
        found = []
        for line in fsutil.read_lines(os.path.join(paths.da_user_dir(self.name), "domains.list")):
            try:
                found.append(validate.domain(line))
            except validate.ValidationError:
                continue
        return sorted(set(found))

    def owns_domain(self, domain):
        return domain in self.domains()


def account(name):
    try:
        name = validate.username(name)
    except validate.ValidationError:
        return None
    user_dir = paths.da_user_dir(name)
    conf_path = os.path.join(user_dir, "user.conf")
    if os.path.islink(user_dir) or not os.path.isfile(conf_path):
        return None
    conf = fsutil.read_kv(conf_path)
    if conf.get("username", name) != name:
        return None
    try:
        pw = pwd.getpwnam(name)
    except KeyError:
        return None
    if pw.pw_uid == 0 or not pw.pw_dir.startswith("/"):
        return None
    return Account(name, conf, pw)


def all_usernames():
    try:
        entries = os.listdir(paths.DA_USERS)
    except FileNotFoundError:
        return []
    names = []
    for entry in entries:
        if validate.USERNAME.match(entry) and os.path.isfile(os.path.join(paths.DA_USERS, entry, "user.conf")):
            names.append(entry)
    return sorted(names)


def webserver():
    value = fsutil.read_kv(paths.CB_OPTIONS).get("webserver", "apache").strip()
    return value if value in WEBSERVERS else "apache"


def queue_rewrite(username):
    validate.username(username)
    line = "action=rewrite&value=httpd&user=%s\n" % username
    fd = os.open(paths.DA_TASK_QUEUE, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        os.write(fd, line.encode("ascii"))
    finally:
        os.close(fd)


def _limit_number(conf, key, default, low, high):
    raw = conf.get(key, "").strip()
    if raw == "unlimited":
        return high
    if re.match(r"^[0-9]{1,6}$", raw):
        return max(low, min(high, int(raw)))
    return default


def _limit_pattern(conf, key, default, check):
    raw = conf.get(key, "").strip()
    if not raw:
        return default
    try:
        return check(raw)
    except validate.ValidationError:
        return default


def _memory_value(raw):
    raw = raw.upper() if raw != "infinity" else raw
    if raw.isdigit():
        raw += "M"
    return validate.memory(raw)


def _cpu_value(raw):
    if raw.isdigit():
        raw += "%"
    return validate.cpu_quota(raw)


def limits(acct, settings):
    conf = acct.conf
    defaults = settings["defaults"]
    flag = conf.get("pyapps", "").strip().lower()
    if acct.is_admin:
        enabled = True
    elif flag in ("on", "yes", "1", "true"):
        enabled = True
    elif flag in ("off", "no", "0", "false"):
        enabled = False
    else:
        enabled = bool(defaults["enabled"])
    return {
        "enabled": enabled,
        "max_apps": _limit_number(conf, "pyapps_max_apps", defaults["max_apps"], 0, 100),
        "max_workers": _limit_number(conf, "pyapps_max_workers", defaults["max_workers"], 1, 64),
        "memory_max": _limit_pattern(conf, "pyapps_memory_max", defaults["memory_max"], _memory_value),
        "cpu_quota": _limit_pattern(conf, "pyapps_cpu_quota", defaults["cpu_quota"], _cpu_value),
        "tasks_max": defaults["tasks_max"],
    }


def distro():
    info = fsutil.read_kv("/etc/os-release")
    ident = info.get("ID", "").strip('"')
    version = info.get("VERSION_ID", "").strip('"')
    return "%s %s" % (ident, version)
