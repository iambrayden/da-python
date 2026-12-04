import os

from . import da, fsutil, paths, registry, validate

KINDS = ("nginx", "httpd", "ols")
CUST_SUFFIX = {"nginx": "cust_nginx", "httpd": "cust_httpd", "ols": "cust_openlitespeed"}
NGINX_ROOT_LOCATION = r"location ~ ^/(?!\.well-known/)"


def _upstream(record):
    port = validate.integer(record["port"], "port", 1025, 65535)
    return "127.0.0.1:%d" % port


def _ordered(records):
    return sorted(records, key=lambda r: (-len(r.get("path", "")), r["name"]))


def _nginx_headers():
    return [
        "        proxy_http_version 1.1;",
        "        proxy_set_header Host $host;",
        "        proxy_set_header X-Real-IP $remote_addr;",
        "        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;",
        "        proxy_set_header X-Forwarded-Proto $scheme;",
        "        proxy_set_header X-Forwarded-Host $host;",
        "        proxy_set_header Upgrade $http_upgrade;",
        "        proxy_set_header Connection $http_connection;",
        "        proxy_read_timeout 300s;",
        "        proxy_send_timeout 300s;",
        "        proxy_redirect off;",
    ]


def render_nginx(records):
    out = []
    for record in _ordered(records):
        sub = validate.subpath(record.get("path", ""))
        upstream = _upstream(record)
        if sub:
            out.append("    location = %s {" % sub)
            out.append("        return 301 $scheme://$host%s/$is_args$args;" % sub)
            out.append("    }")
            out.append("    location ^~ %s/ {" % sub)
        else:
            out.append("    %s {" % NGINX_ROOT_LOCATION)
        out.append("        proxy_pass http://%s;" % upstream)
        out.extend(_nginx_headers())
        out.append("    }")
    return "\n".join(out) + "\n" if out else ""


def render_httpd(records):
    if not records:
        return ""
    out = [
        "<IfModule mod_proxy.c>",
        "    ProxyRequests Off",
        "    ProxyPreserveHost On",
        "    ProxyPass /.well-known/acme-challenge !",
    ]
    for record in _ordered(records):
        sub = validate.subpath(record.get("path", ""))
        upstream = _upstream(record)
        if sub:
            out.append("    ProxyPassMatch ^%s$ !" % sub)
            out.append("    RedirectMatch 301 ^%s$ %s/" % (sub, sub))
            out.append("    ProxyPass %s/ http://%s%s/ upgrade=websocket timeout=300" % (sub, upstream, sub))
            out.append("    ProxyPassReverse %s/ http://%s%s/" % (sub, upstream, sub))
        else:
            out.append("    ProxyPass / http://%s/ upgrade=websocket timeout=300" % upstream)
            out.append("    ProxyPassReverse / http://%s/" % upstream)
    out.append("    <IfModule mod_headers.c>")
    out.append("        RequestHeader set X-Forwarded-Proto expr=%{REQUEST_SCHEME}")
    out.append("    </IfModule>")
    out.append("</IfModule>")
    return "\n".join(out) + "\n"


def render_ols(records):
    out = []
    for record in _ordered(records):
        sub = validate.subpath(record.get("path", ""))
        handler = "pyapp_%s_%s" % (validate.username(record["user"]), validate.app_name(record["name"]).replace("-", "_"))
        out.append("extprocessor %s {" % handler)
        out.append("  type                    proxy")
        out.append("  address                 %s" % _upstream(record))
        out.append("  maxConns                100")
        out.append("  pcKeepAliveTimeout      60")
        out.append("  initTimeout             60")
        out.append("  retryTimeout            0")
        out.append("  respBuffer              0")
        out.append("}")
        out.append("context %s/ {" % sub)
        out.append("  type                    proxy")
        out.append("  handler                 %s" % handler)
        out.append("  addDefaultCharset       off")
        out.append("}")
    return "\n".join(out) + "\n" if out else ""


RENDERERS = {"nginx": render_nginx, "httpd": render_httpd, "ols": render_ols}


def include_block(user, domain, kind):
    target = paths.proxy_file(user, domain, kind)
    if kind == "nginx":
        line = "include %s;" % target
    elif kind == "httpd":
        line = "IncludeOptional %s" % target
    else:
        line = "include %s" % target
    return ["|*if !SUB|", line, "|*endif|"]


def _cust_path(user, domain, kind):
    return os.path.join(paths.da_user_dir(user), "domains", "%s.%s" % (domain, CUST_SUFFIX[kind]))


def read_lines(path):
    try:
        with open(path, "r", encoding="utf-8", errors="surrogateescape") as handle:
            return handle.read().splitlines()
    except FileNotFoundError:
        return None


def strip_block(lines, block):
    out = []
    i = 0
    size = len(block)
    while i < len(lines):
        if [l.strip() for l in lines[i:i + size]] == block:
            i += size
            continue
        out.append(lines[i])
        i += 1
    return out


def write_cust(path, lines):
    directory = os.path.dirname(path)
    if not os.path.isdir(directory) or os.path.islink(directory):
        return False
    if os.path.islink(path):
        raise fsutil.UnsafePathError("%s is a symbolic link" % path)
    if not any(l.strip() for l in lines):
        fsutil.remove(path)
        return True
    try:
        st = os.lstat(path)
        uid, gid, mode = st.st_uid, st.st_gid, st.st_mode & 0o777
    except FileNotFoundError:
        dst = os.stat(directory)
        uid, gid, mode = dst.st_uid, dst.st_gid, 0o640
    data = "\n".join(lines) + "\n"
    fsutil.atomic_write(path, data.encode("utf-8", errors="surrogateescape"), mode, uid, gid)
    return True


def _set_include(user, domain, kind, present):
    path = _cust_path(user, domain, kind)
    lines = read_lines(path)
    block = include_block(user, domain, kind)
    if lines is None:
        if not present:
            return False
        lines = []
    cleaned = strip_block(lines, block)
    updated = block + cleaned if present else cleaned
    if updated == lines:
        return False
    return write_cust(path, updated)


def sync_domain(user, domain, queue=True):
    validate.username(user)
    validate.domain(domain)
    records = [r for r in registry.user_apps(user) if r.get("domain") == domain and isinstance(r.get("port"), int)]
    changed = False
    user_dir = os.path.join(paths.PROXY_DIR, user)
    if records:
        fsutil.ensure_dir("/etc/pyapps", 0o755)
        fsutil.ensure_dir(paths.PROXY_DIR, 0o755)
        fsutil.ensure_dir(user_dir, 0o755)
        for kind in KINDS:
            target = paths.proxy_file(user, domain, kind)
            content = RENDERERS[kind](records)
            current = None
            try:
                with open(target, "r", encoding="utf-8") as handle:
                    current = handle.read()
            except FileNotFoundError:
                pass
            if current != content:
                fsutil.atomic_write(target, content, 0o644)
                changed = True
            if _set_include(user, domain, kind, True):
                changed = True
    else:
        for kind in KINDS:
            if _set_include(user, domain, kind, False):
                changed = True
            if fsutil.remove(paths.proxy_file(user, domain, kind)):
                changed = True
        try:
            os.rmdir(user_dir)
        except OSError:
            pass
    if changed and queue:
        da.queue_rewrite(user)
    return changed


def domain_files(user):
    try:
        entries = os.listdir(os.path.join(paths.PROXY_DIR, user))
    except FileNotFoundError:
        return []
    domains = set()
    for entry in entries:
        for kind in KINDS:
            suffix = ".%s.conf" % kind
            if entry.endswith(suffix):
                domains.add(entry[: -len(suffix)])
    return sorted(d for d in domains if validate.DOMAIN.match(d))


def proxy_users():
    try:
        entries = os.listdir(paths.PROXY_DIR)
    except FileNotFoundError:
        return []
    return sorted(e for e in entries if validate.USERNAME.match(e))
