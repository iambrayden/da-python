import glob
import os
import re
import subprocess

from . import fsutil, paths, settings as settings_mod, validate

_DIR_PATTERN = re.compile(r"^cpython-3\.(\d+)\.(\d+)-linux-[a-z0-9_]+-(gnu|musl)$", re.ASCII)


def uv_env():
    return {
        "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
        "HOME": "/root",
        "LANG": "C.UTF-8",
        "UV_PYTHON_INSTALL_DIR": paths.PYTHON_DIR,
        "UV_PYTHON_BIN_DIR": paths.PYTHON_BIN_DIR,
        "UV_CACHE_DIR": paths.UV_CACHE,
        "UV_NO_CONFIG": "1",
    }


def uv_version():
    if not os.path.isfile(paths.UV_BIN):
        return ""
    try:
        out = subprocess.run([paths.UV_BIN, "--version"], env=uv_env(), capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return ""
    return out.stdout.strip()


def installed():
    found = {}
    for entry in glob.glob(os.path.join(paths.PYTHON_DIR, "cpython-3.*")):
        name = os.path.basename(entry)
        match = _DIR_PATTERN.match(name)
        if not match or os.path.islink(entry):
            continue
        minor, patch = int(match.group(1)), int(match.group(2))
        interpreter = os.path.join(entry, "bin", "python3.%d" % minor)
        if not os.path.isfile(interpreter):
            continue
        version = "3.%d" % minor
        current = found.get(version)
        if current is None or patch > current["patch"]:
            found[version] = {"version": version, "patch": patch, "full": "3.%d.%d" % (minor, patch), "path": interpreter}
    return [found[k] for k in sorted(found, key=settings_mod.version_key)]


def interpreter(version):
    for item in installed():
        if item["version"] == version:
            return item["path"]
    return None


def install(version, log_path):
    validate.python_version(version)
    fsutil.ensure_dir(paths.OPT_DIR, 0o755)
    fsutil.ensure_dir(paths.PYTHON_DIR, 0o755)
    fsutil.ensure_dir(paths.PYTHON_BIN_DIR, 0o755)
    fsutil.ensure_dir(os.path.dirname(paths.UV_CACHE), 0o700)
    fsutil.ensure_dir(paths.UV_CACHE, 0o700)
    return _run_logged([paths.UV_BIN, "python", "install", version], log_path)


def uninstall(version, log_path):
    validate.python_version(version)
    return _run_logged([paths.UV_BIN, "python", "uninstall", version], log_path)


def _run_logged(argv, log_path):
    with open(log_path, "ab") as log:
        log.write(("$ %s\n" % " ".join(argv)).encode("utf-8"))
        log.flush()
        try:
            proc = subprocess.run(argv, env=uv_env(), stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, timeout=1800)
            code = proc.returncode
        except subprocess.TimeoutExpired:
            code = 124
        log.write(("exit status %d\n" % code).encode("utf-8"))
    return code == 0


def run_as_user(acct, workdir, writable, argv, log_path, limits, timeout=1800):
    fsutil.verify_user_path(acct.home, workdir)
    for path in writable:
        fsutil.verify_user_path(acct.home, path)
    cmd = [
        paths.SYSTEMD_RUN,
        "--quiet",
        "--wait",
        "--pipe",
        "--collect",
        "--service-type=exec",
        "--slice=" + paths.SLICE_NAME,
        "-p", "User=" + acct.name,
        "-p", "Group=%d" % acct.gid,
        "-p", "WorkingDirectory=" + workdir,
        "-p", "ProtectSystem=strict",
        "-p", "ProtectHome=read-only",
        "-p", "PrivateTmp=yes",
        "-p", "PrivateDevices=yes",
        "-p", "NoNewPrivileges=yes",
        "-p", "RestrictSUIDSGID=yes",
        "-p", "CapabilityBoundingSet=",
        "-p", "UMask=0027",
        "-p", "MemoryMax=" + limits["memory_max"],
        "-p", "CPUQuota=" + limits["cpu_quota"],
        "-p", "TasksMax=%d" % limits["tasks_max"],
        "-p", "RuntimeMaxSec=%d" % timeout,
    ]
    for path in writable:
        cmd += ["-p", "ReadWritePaths=" + path]
    env = {
        "HOME": workdir,
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "UV_CACHE_DIR": os.path.join(workdir, ".cache", "uv"),
        "XDG_CACHE_HOME": os.path.join(workdir, ".cache"),
        "UV_PYTHON_INSTALL_DIR": paths.PYTHON_DIR,
        "UV_PYTHON_DOWNLOADS": "never",
        "UV_NO_CONFIG": "1",
        "PIP_DISABLE_PIP_VERSION_CHECK": "1",
    }
    for key in sorted(env):
        cmd += ["-E", "%s=%s" % (key, env[key])]
    cmd.append("--")
    cmd.extend(argv)
    with open(log_path, "ab") as log:
        log.write(("$ %s\n" % " ".join(argv)).encode("utf-8"))
        log.flush()
        try:
            proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, timeout=timeout + 60)
            code = proc.returncode
        except subprocess.TimeoutExpired:
            code = 124
        log.write(("exit status %d\n" % code).encode("utf-8"))
    return code == 0
