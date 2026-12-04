import os

DA_ROOT = "/usr/local/directadmin"
DA_USERS = os.path.join(DA_ROOT, "data", "users")
DA_TASK_QUEUE = os.path.join(DA_ROOT, "data", "task.queue")
CB_OPTIONS = os.path.join(DA_ROOT, "custombuild", "options.conf")

PLUGIN_DIR = os.path.join(DA_ROOT, "plugins", "pyapps")
SPOOL_DIR = os.path.join(PLUGIN_DIR, "spool")

VAR_DIR = "/var/lib/pyapps"
SETTINGS_FILE = os.path.join(VAR_DIR, "settings.json")
PORTS_FILE = os.path.join(VAR_DIR, "ports.json")
APPS_DIR = os.path.join(VAR_DIR, "apps")
ENV_DIR = os.path.join(VAR_DIR, "env")
STATE_DIR = os.path.join(VAR_DIR, "state")
LOCK_FILE = os.path.join(VAR_DIR, "registry.lock")
HEARTBEAT_FILE = os.path.join(VAR_DIR, "heartbeat.json")
UNINSTALL_CONFIRM_FILE = os.path.join(VAR_DIR, "uninstall.confirm")

PROXY_DIR = "/etc/pyapps/proxy"

OPT_DIR = "/opt/pyapps"
UV_BIN = os.path.join(OPT_DIR, "bin", "uv")
PYTHON_DIR = os.path.join(OPT_DIR, "python")
PYTHON_BIN_DIR = os.path.join(PYTHON_DIR, "bin")
UV_CACHE = "/var/cache/pyapps/uv"

UNIT_DIR = "/etc/systemd/system"
SLICE_NAME = "pyapps.slice"

SYSTEMCTL = "/usr/bin/systemctl"
SYSTEMD_RUN = "/usr/bin/systemd-run"
JOURNALCTL = "/usr/bin/journalctl"


def app_root(home, app):
    return os.path.join(home, "pyapps", app)


def unit_name(user, app):
    return "pyapp-%s-%s.service" % (user, app)


def unit_path(user, app):
    return os.path.join(UNIT_DIR, unit_name(user, app))


def env_file(user, app):
    return os.path.join(ENV_DIR, user, app + ".env")


def app_record(user, app):
    return os.path.join(APPS_DIR, user, app + ".json")


def user_state_dir(user):
    return os.path.join(STATE_DIR, user)


def user_spool_dir(user):
    return os.path.join(SPOOL_DIR, user)


def da_user_dir(user):
    return os.path.join(DA_USERS, user)


def proxy_file(user, domain, kind):
    return os.path.join(PROXY_DIR, user, "%s.%s.conf" % (domain, kind))
