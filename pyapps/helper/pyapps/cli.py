import json
import os
import sys
import time

from . import apps, da, daemon, fsutil, jobs, paths, proxy, registry, runtime, settings as settings_mod, state, units, validate

HOOKS = (
    "user_destroy_pre",
    "domain_create_post",
    "domain_destroy_pre",
    "domain_change_post",
    "user_suspend_post",
    "user_activate_post",
    "user_create_post",
    "user_modify_post",
)


def _env_user():
    return validate.username(os.environ.get("username", ""))


def _refresh(user):
    acct = da.account(user)
    if acct is None:
        return
    conf = settings_mod.load()
    state.ensure_user_dirs(acct)
    state.write_context(acct, conf)
    reload_needed = False
    for record in registry.user_apps(user):
        if apps.refresh_unit(acct, conf, record):
            reload_needed = True
    if reload_needed:
        units.daemon_reload()
    state.write_apps(acct)


def run_hook(name):
    if name not in HOOKS:
        sys.stderr.write("unknown hook %s\n" % name)
        return 0
    try:
        user = _env_user()
    except validate.ValidationError:
        return 0
    if name == "user_destroy_pre":
        apps.teardown_user(user)
    elif name == "domain_destroy_pre":
        try:
            domain = validate.domain(os.environ.get("domain", ""))
        except validate.ValidationError:
            return 0
        apps.teardown_domain(user, domain)
        _refresh(user)
    elif name == "domain_change_post":
        try:
            old = validate.domain(os.environ.get("domain", ""))
            new = validate.domain(os.environ.get("newdomain", ""))
        except validate.ValidationError:
            return 0
        apps.rename_domain(user, old, new)
        _refresh(user)
    elif name == "user_suspend_post":
        apps.suspend_user(user)
        _refresh(user)
    elif name == "user_activate_post":
        apps.unsuspend_user(user)
        _refresh(user)
    else:
        _refresh(user)
    return 0


def teardown_all():
    for user in registry.users_with_apps():
        apps.teardown_user(user)
    for user in proxy.proxy_users():
        for domain in proxy.domain_files(user):
            try:
                proxy.sync_domain(user, domain)
            except (fsutil.UnsafePathError, OSError):
                continue
    units.daemon_reload()
    return 0


def status():
    conf = settings_mod.load()
    payload = state.admin_payload(conf)
    sys.stdout.write(json.dumps(payload["health"], indent=1, sort_keys=True) + "\n")
    return 0


def install_python(version):
    version = validate.python_version(version)
    conf = settings_mod.load()
    log = "/var/log/pyapps-python-install.log"
    if not runtime.install(version, log):
        sys.stderr.write("installation failed, see %s\n" % log)
        return 1
    if version not in conf["allowed_pythons"]:
        conf["allowed_pythons"] = conf["allowed_pythons"] + [version]
        settings_mod.save(conf)
    return 0


def uninstall_confirmed():
    if os.environ.get("PYAPPS_CONFIRM_UNINSTALL") == "yes":
        return True
    try:
        age = time.time() - os.stat(paths.UNINSTALL_CONFIRM_FILE).st_mtime
    except FileNotFoundError:
        return False
    return age < 3600


USAGE = """usage: pyappsd COMMAND
  daemon                 run the job helper
  init                   create directories and default settings
  sync                   refresh account state once
  resync                 rewrite every unit and proxy config
  hook NAME              run a DirectAdmin hook (reads its environment)
  python-install VER     install and offer a Python version, e.g. 3.12
  status                 print helper health as JSON
  uninstall-check        exit 0 when plugin removal was confirmed
  teardown-all           stop and remove every app unit and proxy config
"""


def main(argv):
    if os.geteuid() != 0:
        sys.stderr.write("pyappsd must run as root\n")
        return 1
    if not argv:
        sys.stderr.write(USAGE)
        return 2
    command, args = argv[0], argv[1:]
    if command == "daemon":
        return daemon.main()
    if command == "init":
        daemon.prepare_dirs()
        return 0
    if command == "sync":
        daemon.prepare_dirs()
        daemon.sync_accounts()
        daemon.publish_status()
        return 0
    if command == "resync":
        jobs.resync_all(settings_mod.load())
        return 0
    if command == "hook" and len(args) == 1:
        return run_hook(args[0])
    if command == "python-install" and len(args) == 1:
        return install_python(args[0])
    if command == "status":
        return status()
    if command == "uninstall-check":
        return 0 if uninstall_confirmed() else 1
    if command == "teardown-all":
        return teardown_all()
    sys.stderr.write(USAGE)
    return 2
