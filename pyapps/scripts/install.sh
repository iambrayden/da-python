#!/bin/bash
set -euo pipefail

PLUGIN_DIR=/usr/local/directadmin/plugins/pyapps
LIB_DIR=/usr/local/lib/pyapps
SBIN=/usr/local/sbin/pyappsd
OPT_DIR=/opt/pyapps
VAR_DIR=/var/lib/pyapps
UNIT_DIR=/etc/systemd/system
PACKAGE_ITEMS=/usr/local/directadmin/data/admin/custom_package_items.conf
UV_VERSION="${PYAPPS_UV_VERSION:-latest}"
MODE="${1:-install}"
TMP_DIR=""

trap '[ -n "$TMP_DIR" ] && rm -rf "$TMP_DIR"' EXIT

say() {
    printf '[pyapps] %s\n' "$*"
}

fail() {
    printf '[pyapps] error: %s\n' "$*" >&2
    exit 1
}

os_release() {
    [ -r /etc/os-release ] || return 0
    awk -F= -v key="$1" '$1 == key { gsub(/"/, "", $2); print $2; exit }' /etc/os-release
}

detect_os() {
    local id version like
    id=$(os_release ID)
    version=$(os_release VERSION_ID)
    like=$(os_release ID_LIKE)
    case "$id" in
        debian|ubuntu) PKG=apt ;;
        almalinux|rocky|rhel|centos|cloudlinux|ol) PKG=dnf ;;
        *)
            case "$like" in
                *debian*) PKG=apt ;;
                *rhel*|*fedora*|*centos*) PKG=dnf ;;
                *) fail "unsupported distribution: ${id:-unknown}" ;;
            esac
            ;;
    esac
    case "$id:${version%%.*}" in
        debian:12|almalinux:9|rocky:9) ;;
        *) say "warning: ${id} ${version} is not a tested target, continuing" ;;
    esac
    say "detected ${id} ${version} (${PKG})"
}

ensure_packages() {
    local missing=0 cmd
    for cmd in python3 curl tar sha256sum logger systemd-run; do
        command -v "$cmd" >/dev/null 2>&1 || missing=1
    done
    [ "$missing" -eq 0 ] && return 0
    say "installing required system packages"
    if [ "$PKG" = apt ]; then
        DEBIAN_FRONTEND=noninteractive apt-get update -qq
        DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends python3 curl ca-certificates tar coreutils bsdutils systemd
    else
        dnf install -y -q python3 curl ca-certificates tar coreutils util-linux systemd
    fi
}

check_python() {
    python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' || fail "python3 3.9 or newer is required for the helper"
    [ -x /usr/bin/python3 ] || fail "/usr/bin/python3 is required for the helper"
}

uv_target() {
    case "$(uname -m)" in
        x86_64|amd64) printf 'x86_64-unknown-linux-gnu' ;;
        aarch64|arm64) printf 'aarch64-unknown-linux-gnu' ;;
        *) fail "unsupported CPU architecture: $(uname -m)" ;;
    esac
}

install_uv() {
    if [ -x "$OPT_DIR/bin/uv" ] && [ "$MODE" = update ] && [ "${PYAPPS_UPGRADE_UV:-no}" != yes ]; then
        return 0
    fi
    if [ -x "$OPT_DIR/bin/uv" ] && [ "$MODE" = install ] && [ -z "${PYAPPS_UV_VERSION:-}" ]; then
        return 0
    fi
    local target base expected actual
    target=$(uv_target)
    if [ "$UV_VERSION" = latest ]; then
        base="https://github.com/astral-sh/uv/releases/latest/download"
    else
        [[ "$UV_VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || fail "PYAPPS_UV_VERSION must look like 0.9.2"
        base="https://github.com/astral-sh/uv/releases/download/${UV_VERSION}"
    fi
    TMP_DIR=$(mktemp -d)
    local tmp="$TMP_DIR"
    say "downloading uv (${UV_VERSION}, ${target})"
    curl -fsSL --retry 3 -o "$tmp/uv.tar.gz" "${base}/uv-${target}.tar.gz"
    curl -fsSL --retry 3 -o "$tmp/uv.sha256" "${base}/uv-${target}.tar.gz.sha256"
    expected=$(awk '{print $1; exit}' "$tmp/uv.sha256")
    actual=$(sha256sum "$tmp/uv.tar.gz" | awk '{print $1}')
    [ -n "$expected" ] && [ "$expected" = "$actual" ] || fail "uv checksum mismatch"
    tar -xzf "$tmp/uv.tar.gz" -C "$tmp"
    install -d -m 0755 "$OPT_DIR" "$OPT_DIR/bin"
    install -m 0755 -o root -g root "$tmp/uv-${target}/uv" "$OPT_DIR/bin/uv.new"
    mv -f "$OPT_DIR/bin/uv.new" "$OPT_DIR/bin/uv"
    rm -rf "$tmp"
    say "installed $("$OPT_DIR/bin/uv" --version)"
}

install_helper() {
    local staging="${LIB_DIR}.new"
    rm -rf "$staging"
    install -d -m 0755 -o root -g root "$staging"
    cp -R "$PLUGIN_DIR/helper/pyapps" "$staging/pyapps"
    find "$staging" -name '__pycache__' -prune -exec rm -rf {} +
    chown -R root:root "$staging"
    find "$staging" -type d -exec chmod 0755 {} +
    find "$staging" -type f -exec chmod 0644 {} +
    rm -rf "${LIB_DIR}.old"
    if [ -d "$LIB_DIR" ]; then
        mv "$LIB_DIR" "${LIB_DIR}.old"
    fi
    mv "$staging" "$LIB_DIR"
    rm -rf "${LIB_DIR}.old"
    install -m 0755 -o root -g root "$PLUGIN_DIR/helper/pyappsd" "$SBIN"
}

create_dirs() {
    install -d -m 0711 -o root -g root "$VAR_DIR" "$VAR_DIR/state" "$VAR_DIR/env"
    install -d -m 0700 -o root -g root "$VAR_DIR/apps" /var/cache/pyapps
    install -d -m 0755 -o root -g root /etc/pyapps /etc/pyapps/proxy "$OPT_DIR" "$OPT_DIR/bin" "$OPT_DIR/python" "$OPT_DIR/python/bin"
    install -d -m 0711 -o root -g root "$PLUGIN_DIR/spool"
}

fix_plugin_permissions() {
    local owner=root
    id diradmin >/dev/null 2>&1 && owner=diradmin
    find "$PLUGIN_DIR" -path "$PLUGIN_DIR/spool" -prune -o -exec chown "$owner:$owner" {} +
    find "$PLUGIN_DIR" -path "$PLUGIN_DIR/spool" -prune -o -type d -exec chmod 0755 {} +
    find "$PLUGIN_DIR" -path "$PLUGIN_DIR/spool" -prune -o -type f -exec chmod 0644 {} +
    chmod 0755 "$PLUGIN_DIR"/user/* "$PLUGIN_DIR"/admin/* "$PLUGIN_DIR"/hooks/*.sh "$PLUGIN_DIR"/scripts/*.sh
    chown root:root "$PLUGIN_DIR/spool"
    chmod 0711 "$PLUGIN_DIR/spool"
}

add_package_item() {
    local key="$1" line="$2"
    touch "$PACKAGE_ITEMS"
    if ! grep -q "^${key}=" "$PACKAGE_ITEMS"; then
        if [ -s "$PACKAGE_ITEMS" ] && [ -n "$(tail -c1 "$PACKAGE_ITEMS")" ]; then
            printf '\n' >> "$PACKAGE_ITEMS"
        fi
        printf '%s=%s\n' "$key" "$line" >> "$PACKAGE_ITEMS"
    fi
}

register_package_items() {
    [ -d "$(dirname "$PACKAGE_ITEMS")" ] || return 0
    add_package_item pyapps "type=checkbox&string=Python Apps&desc=Allow deploying Python web apps&checked=no"
    add_package_item pyapps_max_apps "type=text&string=Python Apps: max apps&desc=Number of apps, empty uses the server default"
    add_package_item pyapps_max_workers "type=text&string=Python Apps: max workers&desc=Gunicorn workers per app, empty uses the server default"
    add_package_item pyapps_memory_max "type=text&string=Python Apps: memory per app&desc=Memory limit such as 512M or 2G, empty uses the server default"
    add_package_item pyapps_cpu_quota "type=text&string=Python Apps: CPU per app&desc=CPU percent per app where 100 is one core, empty uses the server default"
    if id diradmin >/dev/null 2>&1; then
        chown diradmin:diradmin "$PACKAGE_ITEMS"
    fi
}

configure_selinux() {
    if command -v getenforce >/dev/null 2>&1 && [ "$(getenforce)" = Enforcing ] && command -v setsebool >/dev/null 2>&1; then
        say "SELinux is enforcing, allowing the web server to connect to local app ports"
        setsebool -P httpd_can_network_connect 1 || say "warning: could not set httpd_can_network_connect"
    fi
}

install_units() {
    install -m 0644 -o root -g root "$PLUGIN_DIR/systemd/pyappsd.service" "$UNIT_DIR/pyappsd.service"
    install -m 0644 -o root -g root "$PLUGIN_DIR/systemd/pyapps.slice" "$UNIT_DIR/pyapps.slice"
    systemctl daemon-reload
    systemctl enable pyappsd.service >/dev/null 2>&1
    if [ "$MODE" = update ]; then
        systemctl restart pyappsd.service
    else
        systemctl start pyappsd.service
    fi
}

main() {
    [ "$(id -u)" -eq 0 ] || fail "must run as root"
    [ -d /run/systemd/system ] || fail "systemd is required"
    [ -d "$PLUGIN_DIR" ] || fail "$PLUGIN_DIR not found"
    detect_os
    ensure_packages
    check_python
    create_dirs
    install_uv
    install_helper
    fix_plugin_permissions
    "$SBIN" init
    register_package_items
    configure_selinux
    install_units
    if [ "$MODE" = update ]; then
        "$SBIN" resync || say "warning: resync reported an error, run 'pyappsd resync' manually"
    fi
    "$SBIN" sync || true
    say "web server mode: $(awk -F= '$1=="webserver"{print $2}' /usr/local/directadmin/custombuild/options.conf 2>/dev/null || true)"
    say "${MODE} complete"
}

main
