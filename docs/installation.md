# Installation: Applications Icon + Auto-Start at Login

> **Source checkout only.** The install and uninstall scripts used in this guide (`scripts/install.sh` and `scripts/uninstall.sh`) are in the source checkout, not in the release ZIP. If you downloaded the release ZIP, run CineFetch from the unzipped folder with `./server.sh start` instead (see Quick Start in the README), or get a source checkout first if you want the Applications icon and start at login.

This installs CineFetch system-wide on a Mac so that:

- **`CineFetch.app` appears in `/Applications`** with its own icon, available to
  every user account on the machine.
- **The server starts automatically** whenever any user logs in, so the app is
  already running by the time you click the icon.

Two pieces do this work:

| Piece | Path | Job |
|---|---|---|
| App bundle | `/Applications/CineFetch.app` | The icon. Clicking it opens `http://localhost:8080` in your browser (and starts the server if it isn't up). |
| Login agent | `/Library/LaunchAgents/com.cinefetch.server.plist` | Tells `launchd` to run the server headless at every user's login, and to restart it if it crashes. |

Both paths, and every other name-derived string below, come from `app.conf` in
the project root. Nothing in the scripts hardcodes the application name; see
[Renaming the application](#renaming-the-application).

A **LaunchAgent** in `/Library/LaunchAgents` runs once per logged-in user, as
that user. That is what we want here: the server reads the connected iPhone and
writes into the user's own folders, so it must run with their identity and
their file permissions. A LaunchDaemon (running as `root` at boot) would break
folder access and the Finder folder picker.

---

## Requirements

- macOS 12 or later.
- Python 3.10+ (`python3 --version`). If you don't have it: `brew install python@3.12`.
- `ffmpeg`, for video thumbnails: `brew install ffmpeg`. Optional; without it,
  videos show a placeholder and everything else works.
- An administrator account (the install writes to `/Applications` and `/Library`).

---

## Quick install

From the project directory of a source checkout (the release ZIP does not include `scripts/`):

```bash
sudo ./scripts/install.sh
```

Enter your password when prompted. It takes a minute or two, mostly spent
building the Python virtualenv. When it finishes, the server is already
running and CineFetch is in your Applications folder.

To remove everything:

```bash
sudo ./scripts/uninstall.sh          # keeps your caches and logs
sudo ./scripts/uninstall.sh --purge  # deletes them too
```

Neither script ever touches photos you have imported.

---

## What the installer does, step by step

If you would rather do it by hand, or want to know exactly what is being
changed on your machine, this is the whole process. Each step matches a
`==>` heading in the installer's output.

### Step 1: Stop anything already running

```bash
launchctl bootout "gui/$(id -u)/com.cinefetch.server"
```

Unloads a previously installed agent so the files it holds open can be
replaced. Harmless (and expected to fail) on a first install.

### Step 2: Build the app bundle

A macOS app is just a directory with a fixed layout. The installer creates:

```
/Applications/CineFetch.app/
└── Contents/
    ├── Info.plist              ← bundle metadata: name, identifier, icon
    ├── MacOS/
    │   └── CineFetch           ← the executable Finder runs on double-click
    └── Resources/
        ├── app/                ← the Python backend
        ├── static/             ← the web frontend
        ├── run.py
        ├── requirements.txt
        ├── app.conf            ← the app's identity, read at runtime
        ├── CineFetch.icns      ← the icon (generated in step 4)
        └── venv/               ← the bundled virtualenv (created in step 3)
```

By hand:

```bash
sudo rm -rf /Applications/CineFetch.app
sudo mkdir -p /Applications/CineFetch.app/Contents/{MacOS,Resources}

sudo cp -R app static /Applications/CineFetch.app/Contents/Resources/
sudo cp run.py requirements.txt app.conf /Applications/CineFetch.app/Contents/Resources/

# Info.plist is a template: fill in the name and bundle id from app.conf.
sed -e 's|@APP_NAME@|CineFetch|g' -e 's|@BUNDLE_ID@|com.cinefetch.app|g' \
    scripts/Info.plist.in | sudo tee /Applications/CineFetch.app/Contents/Info.plist >/dev/null

sudo cp scripts/launcher.sh /Applications/CineFetch.app/Contents/MacOS/CineFetch
sudo chmod +x /Applications/CineFetch.app/Contents/MacOS/CineFetch
```

`app.conf` is copied into `Resources/` because both the backend and the
launcher script read it at runtime to know their own name.

`Contents/MacOS/CineFetch` is the launcher script (`scripts/launcher.sh`). It
checks whether port 8080 is listening; if not it starts the server and waits
for it, then runs `open http://localhost:8080`. That is why the icon works
whether or not the login agent is loaded.

The whole app is copied into the bundle rather than symlinked to your checkout,
so moving or deleting the project folder later cannot break the installed app.

### Step 3: Create the bundled virtualenv

```bash
sudo python3 -m venv /Applications/CineFetch.app/Contents/Resources/venv
sudo /Applications/CineFetch.app/Contents/Resources/venv/bin/pip install --upgrade pip
sudo /Applications/CineFetch.app/Contents/Resources/venv/bin/pip install \
    -r /Applications/CineFetch.app/Contents/Resources/requirements.txt
```

The virtualenv lives inside the bundle so the installed app has a pinned,
private set of dependencies. Upgrading or removing your system Python packages
cannot break it, and it is deleted along with the bundle at uninstall.

### Step 4: Generate the icon

```bash
sudo /Applications/CineFetch.app/Contents/Resources/venv/bin/python \
    scripts/make_icon.py /Applications/CineFetch.app/Contents/Resources/CineFetch.icns
```

`scripts/make_icon.py` draws the mark with Pillow (already a dependency), emits
every size macOS wants, and packs them with `iconutil`. Running it from the
bundle's virtualenv means no extra install is needed. `Info.plist` points at
the result via `CFBundleIconFile`. The artwork carries no lettering, so a
rename doesn't invalidate it.

To use your own artwork instead, replace `CineFetch.icns` with any `.icns` file
of that name and re-run step 5.

### Step 5: Fix ownership and clear quarantine

```bash
sudo chown -R root:wheel /Applications/CineFetch.app
sudo chmod -R go-w /Applications/CineFetch.app
sudo xattr -dr com.apple.quarantine /Applications/CineFetch.app
sudo touch /Applications/CineFetch.app
```

`root:wheel` is the norm for `/Applications` and stops a non-admin user from
modifying the code that every account runs. Clearing `com.apple.quarantine`
matters when the project was downloaded as a zip: without it, Gatekeeper
refuses to launch the unsigned bundle. `touch` (plus `lsregister`, which the
installer also runs) makes Finder notice the new bundle and draw its icon
instead of a generic one.

### Step 6: Install the login agent

```bash
RES=/Applications/CineFetch.app/Contents/Resources
sed -e 's|@AGENT_LABEL@|com.cinefetch.server|g' -e "s|@RESOURCES@|$RES|g" \
    scripts/launchagent.plist.in > /tmp/com.cinefetch.server.plist

plutil -lint /tmp/com.cinefetch.server.plist
sudo install -o root -g wheel -m 644 \
    /tmp/com.cinefetch.server.plist \
    /Library/LaunchAgents/com.cinefetch.server.plist
```

`launchd` refuses to load an agent that is group- or world-writable, so
ownership and the `644` mode are not optional.

The plist tells `launchd` to run:

```
/Applications/CineFetch.app/Contents/Resources/venv/bin/python \
    /Applications/CineFetch.app/Contents/Resources/run.py --server
```

Key settings:

| Key | Value | Why |
|---|---|---|
| `RunAtLoad` | `true` | Start as soon as the user logs in. |
| `KeepAlive` → `SuccessfulExit` | `false` | Restart on a crash, but *not* on a clean exit. |
| `WorkingDirectory` | the bundle's `Resources` | So `app.main:app` resolves. |
| `ProcessType` | `Background` | Low scheduling priority: never steals CPU from foreground work. |

`--server` runs the server headless: no browser tab, and no auto-reload file
watcher (that is a development convenience and would waste CPU here).

### Step 7: Start it for the current session

```bash
sudo launchctl bootstrap "gui/$(id -u)" /Library/LaunchAgents/com.cinefetch.server.plist
sudo launchctl enable "gui/$(id -u)/com.cinefetch.server"
```

An agent in `/Library/LaunchAgents` is loaded automatically at *the next*
login. `bootstrap` loads it into the session you're in right now, so you don't
have to log out to start using it.

---

## Verifying the install

```bash
# The agent is loaded and running (a PID in the first column, exit code 0):
launchctl print "gui/$(id -u)/com.cinefetch.server" | head -20

# The server answers:
curl -s http://localhost:8080/api/volumes

# The app is where it should be:
ls -la /Applications/CineFetch.app
```

Then open **Applications → CineFetch**. Your browser should open the UI at
`http://localhost:8080` immediately.

---

## Where things live after installing

| What | Path |
|---|---|
| App bundle | `/Applications/CineFetch.app` |
| Login agent | `/Library/LaunchAgents/com.cinefetch.server.plist` |
| Log file | `~/Library/Logs/CineFetch/cinefetch.log` |
| Thumbnail + device caches | `~/Library/Caches/CineFetch/` |

Logs and caches are **per user**: each account gets its own, and one user's
cache is never visible to another.

Run from a checkout instead (`python3 run.py`) and both move next to the code,
as `cinefetch.log` and `.cinefetch_cache/`. The switch is automatic: the app
writes beside its own code when that directory is writable, and falls back to
`~/Library/` when it isn't, which is exactly the case inside a root-owned
bundle. Override either with `CINEFETCH_LOG_DIR` or `CINEFETCH_CACHE_DIR`.

---

## Everyday control

```bash
# Stop the server for this login session
launchctl bootout "gui/$(id -u)/com.cinefetch.server"

# Start it again
launchctl bootstrap "gui/$(id -u)" /Library/LaunchAgents/com.cinefetch.server.plist

# Restart (after changing code and re-running the installer)
launchctl kickstart -k "gui/$(id -u)/com.cinefetch.server"

# Keep it installed but stop it starting at login
launchctl disable "gui/$(id -u)/com.cinefetch.server"

# Re-enable auto-start
launchctl enable "gui/$(id -u)/com.cinefetch.server"
```

`disable`/`enable` are per user, and persist across reboots. So one account can
opt out of auto-start while the rest of the Mac keeps it.

---

## Updating to a newer version

Re-run the installer from the updated source checkout:

```bash
sudo ./scripts/install.sh
```

It stops the agent, rebuilds the bundle from scratch, and starts the new server.
Your caches and logs live outside the bundle and survive the update untouched.

---

## Renaming the application

The name lives in one file, `app.conf`:

```
APP_NAME="CineFetch"
APP_SLUG="cinefetch"
APP_PORT="8080"
```

`app/config.py` reads it for the backend, `scripts/_config.sh` sources it for
the installers, and `scripts/launcher.sh` sources the copy inside the bundle.
Change those lines and re-run the installer from the source checkout:

```bash
sudo ./scripts/uninstall.sh   # remove the old bundle and agent first
# edit app.conf
sudo ./scripts/install.sh
```

Everything below follows automatically:

| Derived from | Becomes |
|---|---|
| `APP_NAME` | `/Applications/<name>.app`, `Contents/MacOS/<name>`, `<name>.icns`, `CFBundleName`, FastAPI title, `~/Library/Logs/<name>/`, `~/Library/Caches/<name>/` |
| `APP_SLUG` | `<slug>.log`, `.<slug>_cache/`, logger namespace `<slug>.*`, `<SLUG>_LOG_DIR` and `<SLUG>_CACHE_DIR` env vars, bundle id `com.<slug>.app`, agent label `com.<slug>.server` |
| `APP_PORT` | The address uvicorn binds, the URL the launcher opens, and the port the duplicate-instance check probes |

`APP_SLUG` is spelled out rather than lowercased from `APP_NAME` so that a name
with spaces or punctuation can't produce a surprising filename.

Uninstall **before** editing `app.conf`: the uninstaller derives its targets
from that file, so changing it first leaves the old bundle and login agent
orphaned. If that happens, remove them by hand:

```bash
launchctl bootout "gui/$(id -u)/com.oldname.server"
sudo rm -f /Library/LaunchAgents/com.oldname.server.plist
sudo rm -rf "/Applications/OldName.app"
```

Three things are **not** covered by `app.conf` and need editing by hand:

1. `static/index.html`: the `<title>` and `<h1>`. The frontend is served as a
   static file with no template step, so these are hardcoded by design.
2. Prose in `README.md` and `docs/`.
3. Old per-user data at `~/Library/Logs/<oldname>/` and
   `~/Library/Caches/<oldname>/`, if you want it gone. The thumbnail cache
   rebuilds itself, so deleting it only costs time.

## Multiple users on one Mac

The agent runs once per logged-in user, but the server binds a single port
(`127.0.0.1:8080`). With fast user switching, two accounts logged in at once
would collide on that port.

CineFetch handles this: if the port is already taken, the second user's server
exits cleanly (exit code 0), and `KeepAlive → SuccessfulExit: false` stops
`launchd` from retrying in a loop. In practice the first user to log in owns
the server; the second user's CineFetch icon still opens the UI, but it is the
first user's session, showing their imports and writing to their folders.

If both accounts need their own instance at the same time, give each user their
own copy running on a different port rather than relying on the shared agent.

---

## Troubleshooting

**The icon in Applications is generic / blank.** LaunchServices cached the old
state. Force a re-read:

```bash
sudo touch /Applications/CineFetch.app
/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister -f /Applications/CineFetch.app
killall Finder
```

**"CineFetch is damaged and can't be opened" or Gatekeeper blocks it.** The
bundle is unsigned and was flagged as quarantined:

```bash
sudo xattr -dr com.apple.quarantine /Applications/CineFetch.app
```

**The agent won't load: "Load failed: 5: Input/output error".** Almost always
plist permissions. It must be owned by `root:wheel` with mode `644`:

```bash
sudo chown root:wheel /Library/LaunchAgents/com.cinefetch.server.plist
sudo chmod 644 /Library/LaunchAgents/com.cinefetch.server.plist
plutil -lint /Library/LaunchAgents/com.cinefetch.server.plist
```

**The server isn't running after login.** Check what `launchd` thinks:

```bash
launchctl print "gui/$(id -u)/com.cinefetch.server"
```

Look at `last exit code`. A non-zero value means the server failed to start:
check `~/Library/Logs/CineFetch/cinefetch.log`, and for startup failures that
happen before logging initialises, the unified log:

```bash
log show --predicate 'process == "python"' --last 10m --info
```

**Port 8080 is already in use by something else.** Find the owner:

```bash
lsof -iTCP:8080 -sTCP:LISTEN -n -P
```

To move CineFetch to another port, change `APP_PORT` in `app.conf` and re-run
the installer:

```bash
# in app.conf:  APP_PORT="8137"
sudo ./scripts/install.sh
```

The backend, the launcher, and the login agent all read the port from that one
line, so there is nothing else to edit.

**Imports into Desktop, Documents, or Downloads fail silently.** macOS privacy
protection (TCC) gates those folders, and a background agent has no window to
show the permission prompt on. Either import into `~/Pictures` (not protected),
or grant access explicitly: **System Settings → Privacy & Security → Full Disk
Access**, click **+**, press **Cmd+Shift+G**, and enter
`/Applications/CineFetch.app/Contents/Resources/venv/bin/python`. Then restart
the agent with `launchctl kickstart -k`.

**The iPhone doesn't show up.** Unrelated to the install: see
[Troubleshooting](troubleshooting.md).
