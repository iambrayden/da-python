#!/bin/sh
[ -x /usr/local/sbin/pyappsd ] || exit 0
/usr/local/sbin/pyappsd hook user_activate_post 2>&1 | logger -t pyapps-hook
exit 0
