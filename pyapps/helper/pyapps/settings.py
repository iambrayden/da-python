import copy

from . import fsutil, paths, validate

DEFAULTS = {
    "port_min": 20000,
    "port_max": 29999,
    "allowed_pythons": [],
    "bootstrap_python": "3.12",
    "rate_limit_per_minute": 20,
    "journal_max_lines": 1000,
    "defaults": {
        "enabled": False,
        "max_apps": 3,
        "max_workers": 4,
        "memory_max": "512M",
        "cpu_quota": "100%",
        "tasks_max": 256,
    },
}


def load():
    stored = fsutil.read_json(paths.SETTINGS_FILE, {}) or {}
    merged = copy.deepcopy(DEFAULTS)
    for key, value in stored.items():
        if key == "defaults" and isinstance(value, dict):
            merged["defaults"].update({k: v for k, v in value.items() if k in DEFAULTS["defaults"]})
        elif key in DEFAULTS:
            merged[key] = value
    try:
        return normalize(merged)
    except validate.ValidationError:
        return copy.deepcopy(DEFAULTS)


def normalize(data):
    out = copy.deepcopy(DEFAULTS)
    out["port_min"] = validate.integer(data.get("port_min"), "Port range start", 1025, 65000)
    out["port_max"] = validate.integer(data.get("port_max"), "Port range end", 1035, 65535)
    if out["port_max"] - out["port_min"] < 10:
        raise validate.ValidationError("Port range must contain at least 10 ports")
    pythons = data.get("allowed_pythons", [])
    if not isinstance(pythons, list):
        raise validate.ValidationError("Invalid Python version list")
    out["allowed_pythons"] = sorted(set(validate.python_version(v) for v in pythons), key=version_key)
    boot = data.get("bootstrap_python", "")
    out["bootstrap_python"] = validate.python_version(boot) if boot else ""
    out["rate_limit_per_minute"] = validate.integer(data.get("rate_limit_per_minute"), "Rate limit", 1, 600)
    out["journal_max_lines"] = validate.integer(data.get("journal_max_lines"), "Journal lines", 50, 10000)
    d = data.get("defaults", {})
    out["defaults"] = {
        "enabled": validate.boolean(d.get("enabled")),
        "max_apps": validate.integer(d.get("max_apps"), "Max apps", 0, 100),
        "max_workers": validate.integer(d.get("max_workers"), "Max workers", 1, 64),
        "memory_max": validate.memory(d.get("memory_max", "")),
        "cpu_quota": validate.cpu_quota(d.get("cpu_quota", "")),
        "tasks_max": validate.integer(d.get("tasks_max"), "Tasks max", 16, 65535),
    }
    return out


def save(data):
    clean = normalize(data)
    fsutil.write_json(paths.SETTINGS_FILE, clean, 0o644)
    return clean


def version_key(value):
    major, minor = value.split(".")
    return (int(major), int(minor))
