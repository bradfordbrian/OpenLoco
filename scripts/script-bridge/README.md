# OpenLoco ScriptBridge

ScriptBridge is an optional, local-only automation and scripting channel for OpenLoco, paired with a Python client (`olbridge.py`) and an example autonomous player (`rules_player.py`).

## Enabling ScriptBridge

ScriptBridge is **disabled by default** and has zero runtime overhead when not enabled.

To enable it on POSIX systems (Linux / macOS), set `OPENLOCO_BRIDGE_SOCKET` to a Unix domain socket path before launching OpenLoco:

```bash
OPENLOCO_BRIDGE_SOCKET=/tmp/openloco-bridge.sock ./OpenLoco
```

The socket is created with permissions `0600` (owner read/write only). All incoming requests are queued and executed on the game thread once per frame through OpenLoco's normal `GameCommands` pipeline.

> **Platform note:** The Unix domain socket server is currently implemented for POSIX platforms (`!defined(_WIN32)`). On Windows, `ScriptBridge::poll()` compiles as a no-op.

## Wire Protocol

Newline-delimited JSON over the Unix domain socket: one JSON object per line in, one JSON object per line out. Every request specifies an `"op"` field and may include an optional `"seq"` echoed back in the reply.

### Supported Operations

- **State queries:** `ping`, `info`, `companies`, `towns`, `industries`, `stations` (optional `owner`), `vehicles` (optional `owner`), `objects` (`type`), `tile` (`tx`, `ty`), `area` (`x0`, `y0`, `x1`, `y1`)
- **Game commands:** `do` (`cmd`, `args`, optional `dry`) covering track, signals, train stations, roads, road stations, airports, ports, terraforming, vehicles (create, place, orders, start/stop, refit, clone, pickup, sell), plus `clearCrashedVehicle` to remove a crashed train of the player company, loans, and company rename; plus `raw` for direct register-level command invocation
- **Session & scenario editor control:** `renameCompany`, `setSpeed`, `pause`, `save`, `load`, `startScenario`, `closeWindows`, `editorInit`, `editorOptions`, `editorNext`, `editorGenerate`, `editorSaveScenario`

Coordinates use OpenLoco world units (`32` per tile) or tile coordinates (`tx`/`ty`, `baseZ` where `z = baseZ * 4`).

## Python Client (`olbridge.py`)

`olbridge.py` uses only the Python 3 standard library.

```python
from olbridge import Bridge

b = Bridge("/tmp/openloco-bridge.sock")
print(b.info())
print(b.towns()[:3])
b.do("createTrack", tx=100, ty=100, baseZ=8, rotation=0, trackId=0, trackObjectId=0, dry=True)
```

It can also be run directly from the command line:

```bash
OPENLOCO_BRIDGE_SOCKET=/tmp/openloco-bridge.sock python3 scripts/script-bridge/olbridge.py info
```

## Example Autonomous Player (`rules_player.py`)

`rules_player.py` is an example autonomous player built on `olbridge.py` that demonstrates:

- One consolidated hub station per town (rail, bus, and airport stops join the town's hub)
- Signaled dual-platform passenger rail lines with S-bend crossovers and A* track routing
- Bus feeders connecting neighbouring towns into rail hubs
- Air routes between larger towns when affordable
- Ongoing fleet upgrades, bridge upgrades, and unused-station cleanup

### Usage

Play the currently loaded game:

```bash
python3 scripts/script-bridge/rules_player.py \
  --socket /tmp/openloco-bridge.sock \
  --data-dir ./player-data \
  --log -
```

Or manage a dedicated live save file with autosaves:

```bash
python3 scripts/script-bridge/rules_player.py \
  --socket /tmp/openloco-bridge.sock \
  --clean-save /path/to/start.SV5 \
  --save ./player-data/live.SV5 \
  --data-dir ./player-data
```
