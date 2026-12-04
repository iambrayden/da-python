# pyapps: Python web apps for DirectAdmin

pyapps is a DirectAdmin plugin that lets hosting customers deploy and run their own Python web apps (Flask, Django, FastAPI, anything WSGI or ASGI) from the DirectAdmin user panel. Customers don't need SSH, Passenger or CloudLinux.

Each app runs as the customer's own Unix user under a hardened systemd unit with gunicorn, listens on a private `127.0.0.1` port, and is published on one of the customer's domains (or a sub-path of it) through DirectAdmin's per-domain custom web server configuration. Let's Encrypt keeps working.

- Targets: Debian 12, AlmaLinux 9 and Rocky Linux 9
- Web servers: every CustomBuild `webserver` value (`apache`, `nginx`, `nginx_apache`, `openlitespeed`, plus `litespeed`, which uses the Apache syntax)
- Skin: Evolution (the pages are plain HTML and also work in Enhanced)
- Python runtimes: installed and managed with [uv](https://github.com/astral-sh/uv) under `/opt/pyapps/python`

## Contents

1. [Installing](#installing)
2. [Admin setup](#admin-setup)
3. [Using it as a customer](#using-it-as-a-customer)
4. [How it works](#how-it-works)
5. [DirectAdmin integration points](#directadmin-integration-points)
6. [Updating and removing](#updating-and-removing)
7. [Troubleshooting](#troubleshooting)
8. [Development](#development)

## Installing

### Through the Plugin Manager

1. Download `pyapps.tar.gz` from this repository.
2. In DirectAdmin go to **Admin Level → Extra Features → Plugin Manager → Add plugin** and upload the file.
3. DirectAdmin runs `scripts/install.sh` as part of the upload. When it finishes, **Python Apps** appears in the admin and user menus.

The installer:

- detects the distribution from `/etc/os-release` and installs `python3`, `curl`, `tar`, `coreutils` and `logger` with `apt-get` or `dnf` if any are missing;
- downloads the latest uv release for the CPU architecture (`x86_64` or `aarch64`) from GitHub, verifies its published SHA-256 checksum, and installs it to `/opt/pyapps/bin/uv` (pin a version with `PYAPPS_UV_VERSION=0.9.2`);
- copies the root helper to `/usr/local/lib/pyapps` and `/usr/local/sbin/pyappsd`, where it is owned by root and can't be modified from the plugin directory;
- creates `/var/lib/pyapps`, `/etc/pyapps/proxy` and the job spool `/usr/local/directadmin/plugins/pyapps/spool`;
- registers five custom package items (see [Admin setup](#admin-setup));
- on SELinux-enforcing systems, turns on `httpd_can_network_connect` so the web server can reach app ports;
- installs and starts `pyappsd.service` and `pyapps.slice`.

On its first start, `pyappsd` installs Python 3.12 with uv in the background and offers it to customers. This takes about a minute.

### From a shell

```bash
mkdir -p /usr/local/directadmin/plugins/pyapps
```

```bash
tar -xzf pyapps.tar.gz -C /usr/local/directadmin/plugins/pyapps
```

```bash
/usr/local/directadmin/plugins/pyapps/scripts/install.sh
```

Then enable the plugin in the Plugin Manager if it is not listed as active.

## Admin setup

1. **Check helper health.** Open **Admin Level → Python Apps**. The *Helper health* card should show `running` with a heartbeat a few seconds old.
2. **Install Python versions.** Under *Python versions*, install the versions you want to support (3.9 to 3.14). Use **Offer** and **Hide** to control which installed versions customers can pick. A version that apps still use can't be removed.
3. **Set global settings.**
   - *Port range*: the `127.0.0.1` ports handed out to apps (default 20000–29999). Every app gets one port from the registry, so ports never collide. A port that is already in use on the server is skipped.
   - *Requests per user per minute*: the job rate limit. The panel and the helper both enforce it.
   - *Maximum log lines*: the cap on journal lines a customer can fetch.
   - *Defaults for packages without pyapps settings*: whether apps are enabled by default, and the default limits.
4. **Enable pyapps in packages.** The installer adds these items to `/usr/local/directadmin/data/admin/custom_package_items.conf`, so they appear in every package and in **Modify User**:

   | Item | Meaning | Example |
   |---|---|---|
   | `pyapps` | Checkbox. Turns the feature on or off for the package. | `ON` |
   | `pyapps_max_apps` | Maximum number of apps | `3` |
   | `pyapps_max_workers` | Maximum gunicorn workers per app | `4` |
   | `pyapps_memory_max` | systemd `MemoryMax` per app (`512M`, `2G`, a plain number means MB) | `1G` |
   | `pyapps_cpu_quota` | systemd `CPUQuota` per app, in percent of one core | `150` |

   Admin accounts can always use pyapps. Empty values fall back to the global defaults. As with any custom package item, re-save existing packages (and Reseller packages) so the new items are stored. Users on `package=custom` need a **Modify User** save. Limit changes apply to running apps right away. A `user_modify_post` hook rewrites their units.
5. **After changing the CustomBuild web server**, click **Rewrite all units and proxy configs** under *Maintenance*. Proxy snippets for all four server types are always written, so this step is a safety net and not normally required.

## Using it as a customer

1. Open **Python Apps** in the user menu.
2. Fill in **Create an app**:
   - *Name*: lowercase, 2–31 characters, `^[a-z][a-z0-9-]{1,30}$`
   - *Domain*: one of your domains
   - *Path*: empty for the whole domain, or a sub-path such as `/api`
   - *Python*: one of the versions the administrator offers
   - *Type*: WSGI (Flask, Django) or ASGI (FastAPI, Starlette)
   - *Entrypoint*: `module:callable`, for example `app:app`, `main:app` or `mysite.wsgi:application`
   - *Workers*: capped by the package
3. The helper creates `~/pyapps/<name>`, builds `.venv` with the chosen interpreter, installs gunicorn (and `uvicorn-worker` for ASGI), writes the service and the web server config, and starts the app. If the entrypoint module doesn't exist yet, it creates a small starter file so the URL answers immediately.
4. Upload your code to `~/pyapps/<name>` with the File Manager or FTP, including a `requirements.txt`, then click **Install requirements.txt** on the app page. The install log streams on the page and can also be opened raw.
5. Click **Restart**.

Each app page also has controls to start, stop, restart, and enable or disable start on boot. It has an environment variable editor (one `NAME=value` per line, saved to a `0600` file and loaded with `EnvironmentFile=`), a journal viewer with a line count and a **Refresh** button, and **Delete**. Delete removes the service, the proxy config and the port reservation, and can keep or remove the files.

Apps on a sub-path receive the full path. WSGI apps get `SCRIPT_NAME`, so frameworks build correct URLs. ASGI apps get `PYAPPS_ROOT_PATH`. Pass it to FastAPI as `FastAPI(root_path=os.environ.get("PYAPPS_ROOT_PATH", ""))`, as the sample does. Every app also gets `PYAPPS_APP` and `PYAPPS_PORT`.

Sample apps for testing are in [`samples/`](samples): `flask-app` (WSGI, entrypoint `app:app`) and `fastapi-app` (ASGI, entrypoint `main:app`).

## How it works

```
 DirectAdmin user panel (runs as the user)            root
 ┌─────────────────────────────┐   job file    ┌──────────────────────────────┐
 │ user/index.html             │ ────────────▶ │ pyappsd (systemd service)    │
 │  validate, CSRF, rate limit │  spool/<user> │  re-validate everything      │
 │                             │               │  argv-only subprocesses      │
 │ status.raw / log.raw        │ ◀──────────── │  systemd units, uv, proxy    │
 └─────────────────────────────┘  state/<user> └──────────────────────────────┘
```

### Privilege separation

DirectAdmin runs plugin pages as the logged-in Unix user. pyapps never sets `user_run_as`, `reseller_run_as` or `admin_run_as`, so the pages have no privileges. They only:

1. validate the input against allowlists and check a CSRF token;
2. apply a per-user rate limit and a cap of 20 pending jobs;
3. write a JSON job atomically (temp file, then rename) into `/usr/local/directadmin/plugins/pyapps/spool/<user>/`, a `0700` directory owned by that user inside a root-owned `0711` spool.

`pyappsd` polls the spool every second. For each job it:

- opens the spool directory with `O_NOFOLLOW` and checks the directory and the job file are owned by the account the directory is named after; symlinks, non-regular files and files over 64 KiB are discarded;
- re-reads the account from DirectAdmin (`user.conf`, `domains.list`, package limits) and validates every field again: app names `^[a-z][a-z0-9-]{1,30}$`, entrypoints `^[A-Za-z_][\w.]*:[A-Za-z_]\w*$` (ASCII only), domains against the account's own `domains.list`, paths, Python versions against the admin's allowlist, worker counts against the package;
- applies its own rate limit, independently of the page;
- allows the admin-only actions only when `user.conf` says `usertype=admin`;
- creates directories inside the home with `openat`-style calls that refuse symlinks, then checks the result with `realpath` against the home directory;
- runs anything that touches customer files (venv creation, `uv pip install`, file deletion) as the customer, inside a transient `systemd-run` unit with the same sandbox and resource limits as the app;
- runs every command as an argument list. Nothing goes through a shell;
- writes results to `/var/lib/pyapps/state/<user>/` (`root:<user-group>`, `0750`), which the pages read.

### Files

| Path | Owner | Purpose |
|---|---|---|
| `/usr/local/directadmin/plugins/pyapps/` | diradmin | Plugin pages, hooks, scripts |
| `/usr/local/directadmin/plugins/pyapps/spool/<user>/` | user, `0700` | Job inbox |
| `/usr/local/lib/pyapps/`, `/usr/local/sbin/pyappsd` | root | Helper code |
| `/var/lib/pyapps/settings.json` | root, `0644` | Global settings |
| `/var/lib/pyapps/apps/<user>/<app>.json` | root, `0600` | App registry |
| `/var/lib/pyapps/ports.json` | root, `0600` | Port registry |
| `/var/lib/pyapps/env/<user>/<app>.env` | user, `0600`, in a root `0700` directory | Environment variables (`EnvironmentFile=`) |
| `/var/lib/pyapps/state/<user>/` | root:user, `0750` | Status, jobs, logs for the panel |
| `/etc/pyapps/proxy/<user>/<domain>.{nginx,httpd,ols}.conf` | root | Generated reverse proxy snippets |
| `/etc/systemd/system/pyapp-<user>-<app>.service` | root | App units |
| `/opt/pyapps/bin/uv`, `/opt/pyapps/python/` | root | uv and managed interpreters |
| `/home/<user>/pyapps/<app>/` | user | App code and `.venv` |

The environment file is kept outside the home directory on purpose. systemd reads `EnvironmentFile=` as root, and a file the customer could replace with a symlink would let them read any file on the server.

### The app unit

```ini
[Service]
User=<user>
WorkingDirectory=/home/<user>/pyapps/<app>
EnvironmentFile=-/var/lib/pyapps/env/<user>/<app>.env
ExecStart=/home/<user>/pyapps/<app>/.venv/bin/gunicorn --bind 127.0.0.1:<port> --workers <n> ... <module:callable>
Slice=pyapps.slice
MemoryMax=<package>   CPUQuota=<package>   TasksMax=<default>
ProtectSystem=strict  ProtectHome=read-only  ReadWritePaths=/home/<user>/pyapps/<app>
PrivateTmp=yes  PrivateDevices=yes  NoNewPrivileges=yes  CapabilityBoundingSet=
RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6  RestrictNamespaces=yes ...
```

ASGI apps add `--worker-class uvicorn_worker.UvicornWorker`. Logs go to the journal.

### Web server wiring

For every domain that has apps, pyappsd writes three snippets to `/etc/pyapps/proxy/<user>/` and adds one managed block to each of DirectAdmin's per-domain custom config files, `<domain>.cust_httpd`, `<domain>.cust_nginx` and `<domain>.cust_openlitespeed`, in `/usr/local/directadmin/data/users/<user>/domains/`:

```
|*if !SUB|
include /etc/pyapps/proxy/<user>/<domain>.nginx.conf;
|*endif|
```

The `|*if !SUB|` guard keeps the proxy out of the domain's subdomain virtual hosts, which use the same custom config. Anything else an admin has put in those files through **Custom HTTPD Configurations** is preserved: pyapps only adds or removes its own exact block. After every change it queues `action=rewrite&value=httpd&user=<user>` in DirectAdmin's `task.queue`, and DirectAdmin regenerates the configs itself. pyapps never edits generated configs.

- **nginx and nginx_apache**: a root app uses `location ~ ^/(?!\.well-known/)`. That regex location takes precedence over DirectAdmin's own `location /` (which proxies to Apache in `nginx_apache`) without conflicting with it, and leaves `/.well-known/` to DirectAdmin for ACME challenges. Sub-path apps use `location ^~ /path/` plus a redirect from `/path`. WebSocket upgrades and `X-Forwarded-*` headers are passed.
- **apache and litespeed**: `ProxyPass` with `ProxyPass /.well-known/acme-challenge !` first, sub-paths before the root, `upgrade=websocket`, and `X-Forwarded-Proto` from `mod_headers`.
- **openlitespeed**: a vhost-level `extprocessor` of type `proxy` and a `context` with `type proxy` for each app.

Since all three snippets are written for every domain, switching the CustomBuild web server keeps apps reachable after DirectAdmin's next config rewrite.

### DirectAdmin events

| Hook | Action |
|---|---|
| `user_destroy_pre` | Stop and remove all of the user's units, proxy configs, ports, env files and state |
| `domain_destroy_pre` | Remove the apps on that domain (files stay in `~/pyapps`) |
| `domain_change_post` | Move the domain's apps and proxy config to the new name |
| `domain_create_post` | Refresh the domain list shown in the panel |
| `user_suspend_post` | Record which apps were running, stop and disable them |
| `user_activate_post` | Re-enable start-on-boot apps and start the apps that were running |
| `user_create_post`, `user_modify_post` | Refresh the account state and apply new package limits |

Every 60 seconds pyappsd also reconciles. It removes apps whose account no longer exists (this covers Reseller deletion), stops apps of suspended accounts, and rewrites units whose limits changed.

## DirectAdmin integration points

Each item was checked against docs.directadmin.com before use.

| Integration point | Used as | Source |
|---|---|---|
| Plugin layout `plugin.conf`, `admin/`, `user/`, `hooks/`, `scripts/`, `images/` | Plugin structure | [Plugin structure](https://docs.directadmin.com/developer/plugins/structure.html) |
| `plugin.conf` keys `name`, `author`, `version`, `active` | Plugin metadata | [Plugin structure](https://docs.directadmin.com/developer/plugins/structure.html) |
| `plugin.conf` key `id` | Kept for older DirectAdmin builds. Ignored since 1.654 | [1.654 changelog](https://docs.directadmin.com/changelog/version-1.654.html) |
| `user_run_as` / `admin_run_as` / `reseller_run_as` | Deliberately not set, so pages run as the logged-in user | [1.689 changelog](https://docs.directadmin.com/changelog/version-1.689.html) |
| `/CMD_PLUGINS/pyapps/…`, `/CMD_PLUGINS_ADMIN/pyapps/…`, `images/` served statically | Page URLs, CSS, JS, icons | [Plugin structure](https://docs.directadmin.com/developer/plugins/structure.html) |
| `hooks/user_txt.html`, `hooks/admin_txt.html`, `images/user_icon.svg`, `images/admin_icon.svg` | Menu entries | [Plugin structure](https://docs.directadmin.com/developer/plugins/structure.html) |
| `*.raw` scripts write their own HTTP headers | `status.raw`, `log.raw` | [RAW mode](https://docs.directadmin.com/developer/plugins/raw_mode.html) |
| `#!/usr/local/bin/php`, `QUERY_STRING`, `POST` environment variables | Request parsing | [Writing a plugin](https://docs.directadmin.com/directadmin/customizing-workflow/writing-a-plugin.html) |
| `USERNAME` environment variable | Account name | [Plugin structure](https://docs.directadmin.com/developer/plugins/structure.html) |
| `REQUEST_METHOD`, `SESSION_ID` environment variables | POST detection, CSRF binding | [1.20.6](https://docs.directadmin.com/changelog/version-1.20.6.html), [1.21.3](https://docs.directadmin.com/changelog/version-1.21.3.html), [1.53.0](https://docs.directadmin.com/changelog/version-1.53.0.html) |
| `scripts/install.sh` runs on upload and the plugin is removed if it fails | Installer | [1.694](https://docs.directadmin.com/changelog/version-1.694.html), [1.702](https://docs.directadmin.com/changelog/version-1.702.html) |
| `plugins/<name>/hooks/<HOOK>.sh` | Event hooks | [Hook scripts](https://docs.directadmin.com/developer/hooks/index.html) |
| `user_destroy_pre`, `user_create_post`, `user_modify_post`, `user_suspend_post`, `user_activate_post`, env `username` | Account events | [User/Reseller hooks](https://docs.directadmin.com/developer/hooks/user_reseller_management.html) |
| `domain_create_post`, `domain_destroy_pre`, `domain_change_post`, env `username`, `domain`, `newdomain` | Domain events | [Domain hooks](https://docs.directadmin.com/developer/hooks/domain_management.html) |
| `data/users/<user>/domains/<domain>.cust_httpd`, server types `cust_nginx`, `cust_openlitespeed` (the `CUSTOM` token) | Proxy wiring | [Customizing Apache](https://docs.directadmin.com/webservices/apache/customizing.html), [Customizing users](https://docs.directadmin.com/directadmin/customizing-workflow/customizing-users.html) |
| `\|*if !TOKEN\|` template conditionals, `SUB` token | Keeping proxies out of subdomains | [1.23.0](https://docs.directadmin.com/changelog/version-1.23.0.html), [Customizing Apache](https://docs.directadmin.com/webservices/apache/customizing.html) |
| `action=rewrite&value=httpd&user=<user>` in `/usr/local/directadmin/data/task.queue` | Config regeneration | [Customizing users](https://docs.directadmin.com/directadmin/customizing-workflow/customizing-users.html), [1.62.0](https://docs.directadmin.com/changelog/version-1.62.0.html) |
| `/usr/local/directadmin/custombuild/options.conf` key `webserver` with `apache`, `nginx`, `nginx_apache`, `litespeed`, `openlitespeed` | Server detection | [CustomBuild web services](https://docs.directadmin.com/custombuild/web-services.html) |
| `/usr/local/directadmin/data/admin/custom_package_items.conf` (`type=checkbox`, `type=text`), values stored in `user.conf` | Package limits | [1.23.5](https://docs.directadmin.com/changelog/version-1.23.5.html), [Customizing workflow](https://docs.directadmin.com/directadmin/customizing-workflow/index.html) |
| `user.conf` keys `username`, `usertype`, `suspended` | Account data | [Configuration files](https://docs.directadmin.com/developer/config_files/index.html) |
| `/usr/local/directadmin/data/users/<user>/domains.list` | Domain ownership | [Directories and locations](https://docs.directadmin.com/directadmin/general-usage/directories-and-locations.html), [Customizing users](https://docs.directadmin.com/directadmin/customizing-workflow/customizing-users.html) |
| LiteSpeed needs `ProxyPass` rather than `RewriteRule [P]` | Apache-syntax snippet works for `litespeed` | [1.663](https://docs.directadmin.com/changelog/version-1.663.html) |

### Not confirmed by the documentation

These points are unconfirmed or inconsistent in the docs. The test checklist covers each one on a real server.

1. **Names of `scripts/uninstall.sh` and `scripts/update.sh`.** The docs confirm `scripts/install.sh` and say removal and update are part of the plugin lifecycle, but no page lists the other two file names. The names used are the conventional ones from DirectAdmin's sample plugins.
2. **Plugin ID on upload.** Since 1.654 the ID is the plugin's directory name, but no page says how an uploaded archive's directory is named. The archive keeps `plugin.conf` at its root and sets `id=pyapps`.
3. **Per-domain file name for Apache.** *Customizing Apache* and *Customizing users* use `<domain>.cust_httpd`, while *Directories and locations* says `.cust_apache`. pyapps follows the two detailed pages.
4. **`SUB` in main-domain virtual hosts.** The docs define `SUB` only for subdomain templates. pyapps relies on it being empty or unset for the main domain, so `|*if !SUB|` is true there.
5. **OpenLiteSpeed `extprocessor` inside a DirectAdmin vhost.** DirectAdmin's docs show `include` and `context` blocks inside the generated `virtualHost` and confirm that `|CUSTOM|` sits at its top, but they don't document a vhost-level external app. The snippet follows OpenLiteSpeed's own vhost syntax.
6. **Evolution and `<script>` in plugin output.** The docs don't say whether Evolution executes scripts in plugin output. Every page works without JavaScript, and the script only adds live status and log tailing.
7. **`SESSION_ID` in the plugin environment.** It is documented for skins and general environment loading. If it is missing, the CSRF token is still a per-account secret HMAC, so forms keep working.
8. **User that runs plugin hooks and lifecycle scripts.** The hook docs describe root access for custom scripts but don't name the user for `plugins/*/hooks`. Both need root. The installer fails clearly if it isn't root.

## Updating and removing

**Update.** Extract the new archive over the plugin directory and run the update script:

```bash
tar -xzf pyapps.tar.gz -C /usr/local/directadmin/plugins/pyapps
```

```bash
/usr/local/directadmin/plugins/pyapps/scripts/update.sh
```

`update.sh` reinstalls the helper, restarts `pyappsd`, and rewrites every unit and proxy config with `pyappsd resync`. uv is upgraded only with `PYAPPS_UPGRADE_UV=yes`.

**Remove.** Removing the plugin stops and deletes every app unit and proxy config, so it needs confirmation. Click **Allow plugin removal for 60 minutes** in the admin page and then delete the plugin in the Plugin Manager. From a shell:

```bash
PYAPPS_CONFIRM_UNINSTALL=yes /usr/local/directadmin/plugins/pyapps/scripts/uninstall.sh
```

Customer files in `~/pyapps` are never deleted. `/opt/pyapps` is removed unless `PYAPPS_KEEP_RUNTIMES=yes` is set.

## Troubleshooting

| Symptom | Check |
|---|---|
| Admin page says the helper has not published its status | `systemctl status pyappsd` and `journalctl -u pyappsd -n 100` |
| Customer sees "Python apps are not included in your hosting package" | Run `grep pyapps /usr/local/directadmin/data/users/<user>/user.conf`. If there is no `pyapps=` line, re-save the user's package (or **Modify User** for custom packages) with *Python Apps* ticked. For users under a Reseller, the Reseller's own account must be granted *Python Apps* first. Or turn on *enabled by default* in the admin settings. Then run `pyappsd sync`, or wait up to 60 seconds. Admin accounts are always enabled. |
| Requests stay *queued* | The helper is not running or is busy with a long install. Check the heartbeat on the admin page. |
| App shows *failed* | Open the app page and refresh the log. Usual causes: a wrong entrypoint, missing requirements, an import error. Then run `systemctl status pyapp-<user>-<app>`. |
| App runs but the domain shows the normal site | Look in `task.queue` and the DirectAdmin error log (`/var/log/directadmin/errortaskq.log`) for the rewrite. Check that the generated vhost contains `include /etc/pyapps/proxy/...`: `grep -r pyapps /etc/nginx/ /etc/httpd/conf/extra/ /usr/local/directadmin/data/users/<user>/`. Run `pyappsd resync`. |
| `502 Bad Gateway` | The app is not listening. Check its log and `ss -ltnp | grep <port>`. On SELinux systems, check `getsebool httpd_can_network_connect`. |
| Apache returns the docroot instead of the app | `mod_proxy`, `mod_proxy_http` and `mod_headers` must be loaded. The snippet is wrapped in `<IfModule mod_proxy.c>` so a missing module can't break Apache. |
| Let's Encrypt fails for a proxied domain | `/.well-known/acme-challenge/` is excluded in every snippet. Check that no custom config proxies it. |
| Python install fails | See the install log under *Python versions* or `/var/log/pyapps-python-install.log`. uv downloads interpreters from GitHub, so the server needs outbound HTTPS. |
| Hook errors | Hooks log to syslog with the tag `pyapps-hook`: `journalctl -t pyapps-hook`. |

`pyappsd status` prints the helper health as JSON. `pyappsd resync` rewrites everything from the registry.

## Development

```
pyapps/                  plugin directory, packed into pyapps.tar.gz
  plugin.conf
  admin/ user/           PHP pages (index.html, status.raw, log.raw)
  lib/                   shared PHP
  images/                CSS, JS, icons
  hooks/                 menu templates and DirectAdmin event hooks
  scripts/               install.sh, update.sh, uninstall.sh
  helper/                pyappsd (Python 3.9+, standard library only)
  systemd/               pyappsd.service, pyapps.slice
samples/                 Flask and FastAPI test apps
TESTING.md               test checklist
build.sh                 builds pyapps.tar.gz
```

Rebuild the archive after any change:

```bash
./build.sh
```
