#!/bin/bash
set -uo pipefail

SBIN=/usr/local/sbin/pyappsd
UNIT_DIR=/etc/systemd/system
PACKAGE_ITEMS=/usr/local/directadmin/data/admin/custom_package_items.conf

if [ "$(id -u)" -ne 0 ]; then
    echo "pyapps: uninstall must run as root" >&2
    exit 1
fi

if [ -x "$SBIN" ] && ! "$SBIN" uninstall-check; then
    echo "pyapps: removal refused. Removing the plugin stops and deletes every Python app service and proxy config."
    echo "pyapps: confirm in Admin Level > Python Apps > Maintenance > Allow plugin removal, then remove the plugin again within 60 minutes."
    echo "pyapps: from a shell you can run: PYAPPS_CONFIRM_UNINSTALL=yes $0"
    exit 1
fi

systemctl disable --now pyappsd.service >/dev/null 2>&1 || true

if [ -x "$SBIN" ]; then
    "$SBIN" teardown-all || echo "pyapps: warning: teardown reported errors"
fi

for unit in "$UNIT_DIR"/pyapp-*.service; do
    [ -e "$unit" ] || continue
    systemctl disable --now "$(basename "$unit")" >/dev/null 2>&1 || true
    rm -f "$unit"
done

rm -f "$UNIT_DIR/pyappsd.service" "$UNIT_DIR/pyapps.slice"
systemctl daemon-reload
systemctl reset-failed >/dev/null 2>&1 || true

if [ -f "$PACKAGE_ITEMS" ]; then
    sed -i -E '/^pyapps(_max_apps|_max_workers|_memory_max|_cpu_quota)?=/d' "$PACKAGE_ITEMS"
fi

rm -rf /usr/local/lib/pyapps "$SBIN" /etc/pyapps /var/lib/pyapps /var/cache/pyapps
if [ "${PYAPPS_KEEP_RUNTIMES:-no}" != yes ]; then
    rm -rf /opt/pyapps
fi
rm -rf /usr/local/directadmin/plugins/pyapps/spool

echo "pyapps: removed. App files in each account's ~/pyapps directory were left in place."
exit 0
