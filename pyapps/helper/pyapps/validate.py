import re

APP_NAME = re.compile(r"^[a-z][a-z0-9-]{1,30}$", re.ASCII)
ENTRYPOINT = re.compile(r"^[A-Za-z_][\w.]*:[A-Za-z_]\w*$", re.ASCII)
USERNAME = re.compile(r"^[a-z][a-z0-9]{0,30}$", re.ASCII)
DOMAIN = re.compile(
    r"^(?=.{4,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:[a-z]{2,63}|xn--[a-z0-9-]{1,59})$",
    re.ASCII,
)
SUBPATH = re.compile(r"^(?:/[A-Za-z0-9][A-Za-z0-9_-]{0,62}){1,4}$", re.ASCII)
PYTHON_VERSION = re.compile(r"^3\.(?:9|1[0-9])$", re.ASCII)
JOB_ID = re.compile(r"^[a-f0-9]{24}$", re.ASCII)
ENV_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$", re.ASCII)
MEMORY = re.compile(r"^(?:[1-9][0-9]{0,6}[KMG]|infinity)$", re.ASCII)
CPU_QUOTA = re.compile(r"^[1-9][0-9]{0,4}%$", re.ASCII)

APP_TYPES = ("wsgi", "asgi")
RESERVED_ENV_PREFIXES = ("PYAPPS_",)
RESERVED_ENV_KEYS = frozenset(("SCRIPT_NAME", "HOME", "PYTHONUNBUFFERED"))
MAX_ENV_VARS = 100
MAX_ENV_VALUE = 4096


class ValidationError(ValueError):
    pass


def _str(value, field):
    if not isinstance(value, str):
        raise ValidationError("%s must be a string" % field)
    return value


def app_name(value):
    value = _str(value, "app name")
    if not APP_NAME.match(value):
        raise ValidationError("Invalid app name")
    return value


def username(value):
    value = _str(value, "username")
    if not USERNAME.match(value):
        raise ValidationError("Invalid username")
    return value


def domain(value):
    value = _str(value, "domain").lower()
    if not DOMAIN.match(value):
        raise ValidationError("Invalid domain")
    return value


def subpath(value):
    value = _str(value, "path").strip()
    if value in ("", "/"):
        return ""
    value = value.rstrip("/")
    if not SUBPATH.match(value):
        raise ValidationError("Invalid path: use segments of letters, digits, '-' and '_' such as /app")
    if value.lower() in ("/.well-known",) or value.lower().startswith("/.well-known/"):
        raise ValidationError("Path is reserved")
    return value


def entrypoint(value):
    value = _str(value, "entrypoint")
    if not ENTRYPOINT.match(value) or ".." in value or value.startswith(".") or ".:" in value:
        raise ValidationError("Entrypoint must look like module:callable")
    return value


def python_version(value):
    value = _str(value, "python version")
    if not PYTHON_VERSION.match(value):
        raise ValidationError("Invalid Python version")
    return value


def app_type(value):
    value = _str(value, "app type")
    if value not in APP_TYPES:
        raise ValidationError("App type must be wsgi or asgi")
    return value


def job_id(value):
    value = _str(value, "job id")
    if not JOB_ID.match(value):
        raise ValidationError("Invalid job id")
    return value


def integer(value, field, low, high):
    if isinstance(value, bool):
        raise ValidationError("%s must be a number" % field)
    if isinstance(value, str):
        if not re.match(r"^-?[0-9]{1,9}$", value, re.ASCII):
            raise ValidationError("%s must be a number" % field)
        value = int(value)
    if not isinstance(value, int):
        raise ValidationError("%s must be a number" % field)
    if value < low or value > high:
        raise ValidationError("%s must be between %d and %d" % (field, low, high))
    return value


def boolean(value):
    if isinstance(value, bool):
        return value
    if value in ("1", "yes", "on", "ON", "true", 1):
        return True
    if value in ("0", "no", "off", "OFF", "false", "", 0, None):
        return False
    raise ValidationError("Invalid boolean")


def memory(value):
    value = _str(value, "memory limit").strip()
    if not MEMORY.match(value):
        raise ValidationError("Memory limit must look like 512M, 2G or infinity")
    return value


def cpu_quota(value):
    value = _str(value, "CPU quota").strip()
    if not CPU_QUOTA.match(value):
        raise ValidationError("CPU quota must look like 100%")
    return value


def env_vars(items):
    if not isinstance(items, list):
        raise ValidationError("Environment must be a list")
    if len(items) > MAX_ENV_VARS:
        raise ValidationError("Too many environment variables")
    result = []
    seen = set()
    for item in items:
        if not isinstance(item, dict):
            raise ValidationError("Invalid environment entry")
        key = _str(item.get("key"), "variable name")
        val = _str(item.get("value", ""), "variable value")
        if not ENV_KEY.match(key):
            raise ValidationError("Invalid variable name: %s" % key[:64])
        if key in RESERVED_ENV_KEYS or key.startswith(RESERVED_ENV_PREFIXES):
            raise ValidationError("Variable name is reserved: %s" % key)
        if key in seen:
            raise ValidationError("Duplicate variable: %s" % key)
        if len(val) > MAX_ENV_VALUE:
            raise ValidationError("Value too long for %s" % key)
        if any(ch in val for ch in ("\n", "\r", "\x00")):
            raise ValidationError("Value for %s contains a line break" % key)
        seen.add(key)
        result.append((key, val))
    return result
