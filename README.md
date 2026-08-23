# anki-headless-mcp

Headless Anki in Docker, exposing **AnkiConnect** (8765) and the **Anki MCP server**
(3141) so agents can work with the collection 24/7. Built for a bind-mounted Unraid
`appdata` share and deployed from
[compose-stacks-unraid](https://github.com/tkober/compose-stacks-unraid).

Built on [`ankimcp/headless-anki`](https://github.com/ankimcp/headless-anki)
(`x11-vnc` variant: Xvnc framebuffer + openbox + Anki).

## Why this image exists

The upstream project ships an "addons" variant with AnkiConnect and MCP baked in, but
it is **never pushed to GHCR** — its README marks it *local only*, and the registry
confirms it: `ghcr.io/ankimcp/headless-anki` carries `base-*`, `qt-vnc-*` and
`x11-vnc-*` tags up to v1.5.0, plus two stale `*-addons-v1.2.0` tags. There is no
`addons-v1.4.0`. The addon layer has to be built, so this repo builds it — and fixes
three things a bind-mounted deployment needs:

| Problem | Upstream | Here |
|---|---|---|
| Addons and the pre-seeded profile live in `/data`, which a bind mount **hides** — a fresh appdata share silently loses both | baked into `/data` | staged in `/opt`, copied into `/data` at container start |
| MCP server binds `127.0.0.1` and allowlists only loopback hosts, so it is unreachable from the LAN | manual edit | configured from the environment at start |
| VNC accepts any connection (`-SecurityTypes None`) | no auth | `VNCPASSWORD` enables `VncAuth` |

It also drops privileges (`PUID`/`PGID`), forwards `SIGTERM` to Anki so `docker stop`
closes the collection cleanly, and refuses to start on a config mistake that would
otherwise wedge the MCP server (see [Troubleshooting](#troubleshooting)).

## Deploy

The stack lives in [`deploy/anki_mcp/`](deploy/anki_mcp) — copy that directory into
`compose-stacks-unraid/`, fill in `.env`, and add it in the Unraid Compose Manager.

```bash
cp -r deploy/anki_mcp /path/to/compose-stacks-unraid/
cd /path/to/compose-stacks-unraid/anki_mcp
cp .env.example .env && $EDITOR .env      # VNCPASSWORD is required
```

Ports: `5900` VNC · `8765` AnkiConnect · `3141` MCP. Data: `/mnt/user/appdata/anki-headless`
→ `/data` (**not** `/config` — `/data` is the path Anki is started against).

## First-time setup

The container starts into an empty local collection. To pull down an existing AnkiWeb
collection:

- **Connect via VNC** to `<UNRAID_IP>:5900` and enter the password from `.env`.
  (VNC auth truncates passwords to 8 characters — a protocol limit, not a bug here.)
- **Log in to AnkiWeb** in the virtual desktop: *Tools → Preferences → Syncing →
  AnkiWeb account*, or just click *Sync* in the toolbar and enter the credentials.
- **Trigger the first sync.** When Anki asks whether to upload the local collection or
  download the remote one, choose **Download from AnkiWeb** — the local collection is
  the empty seed profile, and uploading it would overwrite your real decks.
- **Verify** the decks arrived: `curl -s -X POST http://<UNRAID_IP>:8765 -d
  '{"action":"deckNames","version":6}'`
- Afterwards the agent can keep it in sync itself via the MCP `sync` tool.

Once set up, VNC is only needed for occasional GUI work; the port can be removed from
the compose file if you prefer.

## Agent integration

[`agent/anki_agent.py`](agent/anki_agent.py) is a LangGraph ReAct agent over the remote
MCP server (streamable HTTP, bearer auth).

Dependencies are declared inline in the script (PEP 723), so [uv](https://docs.astral.sh/uv/)
resolves them on first run — no venv, no install step.

```bash
export ANTHROPIC_API_KEY=...
export ANKI_MCP_URL=http://<UNRAID_IP>:3141/
export ANKI_MCP_API_KEY=<same value as in the stack's .env>

uv run agent/anki_agent.py --list-tools           # connectivity check, no LLM call
uv run agent/anki_agent.py "Which cards are due in my Japanese deck?"
uv run agent/anki_agent.py "Add 5 N4 vocabulary cards about cooking verbs"
```

The script is executable and carries a `uv run --script` shebang, so
`./agent/anki_agent.py …` works too.

The server exposes 41 tools. The agent is given a focused subset by default
(`get_due_cards`, `add_note`/`add_notes`, `find_notes`, `sync`, …); `--all-tools`
hands it everything.

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `VNCPASSWORD` | *(unset)* | Enables VNC auth. Unset = anyone on the network can connect. |
| `ANKI_MCP_ALLOWED_HOSTS` | *(empty)* | **Required for remote access.** Comma-separated `host:port` values agents dial, e.g. `<UNRAID_IP>:3141`. No scheme. |
| `ANKI_MCP_ALLOWED_ORIGINS` | *(empty)* | Browser origins, **with** scheme. |
| `ANKI_MCP_API_KEY` | *(empty)* | Bearer token for the MCP server. Empty disables auth. Minimum 16 characters. |
| `ANKI_MCP_HOST` / `ANKI_MCP_PORT` | `0.0.0.0` / `3141` | MCP bind address and port. |
| `ANKICONNECT_API_KEY` | *(empty)* | AnkiConnect API key. Empty disables auth. |
| `ANKICONNECT_BIND` / `ANKICONNECT_PORT` | `0.0.0.0` / `8765` | AnkiConnect bind address and port. |
| `ANKICONNECT_CORS` | `http://localhost` | AnkiConnect CORS origin list. |
| `PUID` / `PGID` | *(unset → root)* | Drop privileges. Unraid: `99`/`100`. |
| `VNC_GEOMETRY` | `1920x1080` | Virtual desktop size. |

These keys are re-applied to the addons' `config.json` on every start, so the stack
file stays the source of truth for networking. Every other addon setting you change in
the Anki GUI is left alone and persists.

### Build

```bash
docker build -t anki-headless-mcp:local .
# different addon set:
docker build --build-arg ADDON_IDS="2055492159 124672614 1463041493" -t anki-headless-mcp:local .
```

CI publishes `ghcr.io/tkober/anki-headless-mcp:latest` for amd64 and arm64 on pushes to
`main`. Addons are fetched from AnkiWeb at build time, so a `workflow_dispatch` rebuild
picks up new addon releases.

## Troubleshooting

**Container is healthy, AnkiConnect answers, but port 3141 is dead.**
The MCP addon reports config mistakes through a *modal Qt dialog* raised on profile
open — headless, nobody dismisses it, and it is raised **before** the server starts.
The result is a container that looks fine while the MCP server never comes up, with no
error in any log. The entrypoint validates the settings that trigger it (API key
shorter than 16 characters or padded with whitespace, a scheme in
`ANKI_MCP_ALLOWED_HOSTS`, a missing scheme in `ANKI_MCP_ALLOWED_ORIGINS`) and refuses
to start with an explicit message instead. If you hit it anyway, connect via VNC —
the dialog will be on screen.

**HTTP 421 from the MCP server.** The `Host` header is not in
`ANKI_MCP_ALLOWED_HOSTS`. This is DNS-rebinding protection; add the exact `host:port`
clients dial.

**HTTP 403.** Wrong or missing `Authorization: Bearer` token (or, for a browser client,
an `Origin` missing from `ANKI_MCP_ALLOWED_ORIGINS`).

**Addons disappeared after recreating the container.** They should not — they are
re-copied from `/opt/anki-addons` on every start. If they did, the volume is not
mounted at `/data`.

**First start takes ~30 s longer.** The MCP addon downloads `pydantic_core` from PyPI
once and caches it under `addons21/124672614/_cache`, which survives on the volume.

**Vendor conflict warnings in the log.** The MCP addon warns that AnkiConnect already
imported `typing_extensions`, `protobuf`, `certifi`, `urllib3`. Harmless — both addons
work with those versions.
