# Test checklist

Run the whole checklist on two clean servers with a current DirectAdmin and the Evolution skin:

- **Debian 12**
- **AlmaLinux 9** (or Rocky Linux 9) with SELinux enforcing

On each server, run section A once. Then run sections B to F once per web server mode: `nginx`, `apache`, `nginx_apache`, `openlitespeed`, and optionally `litespeed`. Switch modes with:

```bash
cd /usr/local/directadmin/custombuild && ./build set webserver nginx_apache && ./build set php1_mode php-fpm && ./build update && ./build all d && ./build rewrite_confs
```

After every switch, run the checks in [Switching web server](#e-switching-web-server).

Set up these accounts:

- `alice`: a user on a package with `pyapps=ON`, `pyapps_max_apps=2`, `pyapps_max_workers=2`, `pyapps_memory_max=256M` and `pyapps_cpu_quota=50`, owning `alice.test` and the subdomain `sub.alice.test` with Let's Encrypt
- `bob`: a user on a package without pyapps, owning `bob.test`
- `reseller1`: a reseller with one user `carol` with `pyapps=ON`

## Results grid

| Section | Debian 12 nginx | Debian 12 apache | Debian 12 nginx_apache | Debian 12 openlitespeed | Alma 9 nginx | Alma 9 apache | Alma 9 nginx_apache | Alma 9 openlitespeed |
|---|---|---|---|---|---|---|---|---|
| A Install | | | | | | | | |
| B User panel | | | | | | | | |
| C Proxy and TLS | | | | | | | | |
| D Admin panel | | | | | | | | |
| E Switching web server | | | | | | | | |
| F Hooks | | | | | | | | |
| G Security | | | | | | | | |
| H Update and removal | | | | | | | | |

## A. Install

- [ ] Upload `pyapps.tar.gz` in **Plugin Manager**. The upload succeeds and the output ends with `install complete`.
- [ ] `systemctl is-active pyappsd` prints `active`, and `systemctl is-enabled pyappsd` prints `enabled`.
- [ ] `ls -ld /usr/local/directadmin/plugins/pyapps/spool` shows `drwx--x--x root root`.
- [ ] `/opt/pyapps/bin/uv --version` works.
- [ ] Within two minutes, `pyappsd status` lists Python 3.12 as installed, and the admin page offers it.
- [ ] `custom_package_items.conf` contains the five `pyapps*` items exactly once. Run `scripts/install.sh` again and check that they are not duplicated.
- [ ] The items show up in **Package Manager → Modify** and in **Modify User**.
- [ ] **Python Apps** appears in the admin menu and the user menu, with icons.
- [ ] Alma 9: `getsebool httpd_can_network_connect` prints `on`.
- [ ] The plugin ID in Plugin Manager is `pyapps`. This confirms the archive naming.

## B. User panel (as alice)

- [ ] The page loads in Evolution with no PHP errors. The create form lists `alice.test` and `sub.alice.test`, and Python 3.12.
- [ ] Logged in as bob, the page says the feature is not available. Posting a forged `create` form with a valid token produces an error in bob's job list, and no unit is created.
- [ ] Create `web` on `alice.test`, path empty, WSGI, entrypoint `app:app`, 2 workers. The job goes from queued to done, and the page reloads by itself.
- [ ] `~alice/pyapps/web/app.py` and `.venv` exist and are owned by alice.
- [ ] `https://alice.test/` shows the starter page.
- [ ] Upload `samples/flask-app` to `~/pyapps/web`, then click **Install requirements.txt**. The install log streams live, and Flask is installed.
- [ ] Restart. `https://alice.test/` returns the sample JSON with `"scheme": "https"` and `health_url` `https://alice.test/health`, and `/health` returns `ok`.
- [ ] Create `api` on `alice.test`, path `/api`, ASGI, entrypoint `main:app`. Upload `samples/fastapi-app`, install the requirements and restart. `https://alice.test/api/` returns `health_url` under `/api/`, and `/api/docs` loads the OpenAPI UI with working requests.
- [ ] `https://alice.test/api` redirects to `/api/`.
- [ ] A third app is refused with a message about the app limit. A request for 3 workers is refused.
- [ ] Stop, Start and Restart change the status badge and uptime. **Disable on boot** followed by `systemctl is-enabled pyapp-alice-web` prints `disabled`. Enable it again.
- [ ] Set ``GREETING=a "q" $HOME `id` `` in the env editor and save. After the restart, the `message` field on `/` shows that value exactly, unexpanded. `ls -l /var/lib/pyapps/env/alice/web.env` shows `-rw------- alice`.
- [ ] Setting `PYAPPS_PORT=1`, `HOME=/` or `1BAD=x` is rejected.
- [ ] Logs: change the line count and click **Refresh**. Recent gunicorn access lines appear.
- [ ] `systemctl show pyapp-alice-web -p MemoryMax,CPUQuotaPerSecUSec,TasksMax,User` shows 256M, 500ms, the default TasksMax and alice.
- [ ] Delete `api` with **Keep files**. The unit, the port and the `/api` proxy are gone, and `~/pyapps/api` remains.
- [ ] Delete it again without keeping files: re-create it first, then delete it with the box unchecked. `~/pyapps/api` is removed.
- [ ] Delete is refused when the typed confirmation doesn't match the app name.
- [ ] Submit 25 requests quickly. The panel throttles after the limit and shows a message, and the helper doesn't run more than the limit.
- [ ] With JavaScript disabled in the browser, every action still works, using a manual reload for status.

## C. Proxy and TLS

- [ ] `grep -A2 pyapps /usr/local/directadmin/data/users/alice/domains/alice.test.cust_*` shows the managed block in all three files.
- [ ] The generated vhost includes the snippet for `alice.test` and not for `sub.alice.test`:
  - nginx: `/etc/nginx/nginx-vhosts.conf` and `/usr/local/directadmin/data/users/alice/nginx.conf`
  - apache: `/usr/local/directadmin/data/users/alice/httpd.conf`
  - openlitespeed: `/usr/local/lsws/conf/httpd-vhosts.conf` and the user's `openlitespeed.conf`
- [ ] `https://sub.alice.test/` still serves its own docroot.
- [ ] `nginx -t`, `apachectl -t` and `/usr/local/lsws/bin/openlitespeed -t` pass for the active server.
- [ ] Put a test file in `public_html/.well-known/acme-challenge/` and fetch it over HTTP. The web server serves it, not the app.
- [ ] Renew or re-issue the Let's Encrypt certificate for `alice.test` and `www.alice.test` from the panel. It succeeds.
- [ ] HTTP to HTTPS redirects still work when they are enabled for the domain.
- [ ] A WebSocket handshake through the proxy (for example `websocat wss://alice.test/api/ws` against a test endpoint) gets `101`.
- [ ] Add your own line in **Custom HTTPD Configurations** for `alice.test`, then create and delete an app. Your line survives both.
- [ ] openlitespeed: requests to `/api/` reach the ASGI app, and `X-Forwarded-For` holds the client IP. Look for vhost errors in `/usr/local/lsws/logs/error.log`.
- [ ] nginx_apache: a PHP file in `public_html` returns 404 from the app when the root app is active. When only `/api` is proxied, PHP is still served by Apache.

## D. Admin panel

- [ ] *Helper health* shows running, a recent heartbeat, the web server mode, uv and the distribution.
- [ ] Install Python 3.11. The log streams, and the version appears with *Offered* unchecked or checked depending on the box. **Hide** removes it from alice's create form.
- [ ] Removing 3.12 while `web` uses it is refused. Remove 3.11.
- [ ] Change the port range to `30000-30009`, create an app, and check that its port is in the new range. Ten apps exhaust the range with a clear message.
- [ ] The *All apps* table lists alice's and carol's apps, and stop and restart work from the table.
- [ ] Change `pyapps_memory_max` on alice's package to `300M` and save. Within 60 seconds, `MemoryMax` of the running unit is 300M and the app keeps running.
- [ ] **Rewrite all units and proxy configs** completes and queues a rewrite per user.

## E. Switching web server

- [ ] After `./build set webserver <mode>`, `./build ...` and `./build rewrite_confs`, alice's apps answer without any pyapps action.
- [ ] `pyappsd resync` followed by a config test passes.

## F. Hooks

- [ ] Suspend alice. Her units are stopped and disabled, and the domain shows the suspended page.
- [ ] Unsuspend alice. The apps that were running before start again, and start on boot is restored.
- [ ] Rename `alice.test` to `alice2.test` with **Change Domain**. The app record, the proxy files and the custom block move, and `https://alice2.test/` serves the app after the certificate is issued.
- [ ] Delete the domain with an app. The unit, proxy and port are removed, and the files remain in `~/pyapps`.
- [ ] Create a new domain for alice. It appears in the create form within a few seconds.
- [ ] Delete carol through reseller1. `pyapp-carol-*` units, `/var/lib/pyapps/*/carol` and `/etc/pyapps/proxy/carol` are gone.
- [ ] Delete reseller1 with its users. Everything left over is cleaned up within 60 seconds.
- [ ] `journalctl -t pyapps-hook` shows no errors.

## G. Security

- [ ] Replace `~alice/pyapps/web` with a symlink to `/etc`, then run **Install requirements** and **Delete**. Both are refused, and nothing outside the home directory changes.
- [ ] Make `~alice/pyapps` a symlink to `/root`, then create an app. It is refused.
- [ ] As alice over SSH or cron, drop a job file in the spool with `"action": "admin_settings"`. It is rejected.
- [ ] Drop a job as a symlink, and a file larger than 64 KiB. Both are discarded.
- [ ] As alice, write a job for bob's domain or with an entrypoint such as `app:app; id`. It is rejected.
- [ ] As alice, `cat /var/lib/pyapps/state/bob/apps.json` and `ls /usr/local/directadmin/plugins/pyapps/spool/bob` both fail with permission denied.
- [ ] Inside an app, `open('/home/bob/x', 'w')` and writes outside the app directory fail, and `/tmp` is private.
- [ ] Each form without the token, or with a token from another session, is rejected.
- [ ] `/CMD_PLUGINS/pyapps/log.raw?app=../../etc&kind=install` and `/CMD_PLUGINS_ADMIN/pyapps/log.raw?version=../x` return an error.

## H. Update and removal

- [ ] Extract the archive over the plugin directory and run `scripts/update.sh`. pyappsd restarts, apps keep running, and settings and package items are unchanged.
- [ ] Delete the plugin in Plugin Manager without confirmation. It is refused, and the apps keep running.
- [ ] Click **Allow plugin removal for 60 minutes** and delete the plugin. All `pyapp-*` units, proxy blocks and snippets, the five package items, `/usr/local/lib/pyapps`, `/var/lib/pyapps` and `/etc/pyapps` are removed. `~/pyapps` directories remain. The domains serve their normal sites after the rewrite.
- [ ] Reinstall from scratch to confirm a clean install works after removal.
