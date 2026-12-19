#!/usr/bin/env python3
"""rules_player.py - example autonomous rules-based player for OpenLoco's ScriptBridge.

Talks to OpenLoco over the ScriptBridge Unix socket (olbridge.py) and plays by these rules:
  * one hub station per town; every platform / bus stop / airport joins the hub (else rolled back)
  * signaled dual-platform passenger rail lines between towns with S-bend crossovers,
    preferring passenger-capable trainsets (DMU/EMU) when unlocked, else best locomotive + cars
  * bus feeders from neighbouring towns into rail hubs (road A*, joins the hub)
  * air routes between larger towns when affordable, airport joining the hub
  * fleet renewal / model upgrades, bridge upgrades, closing unused stations, duplicate-station audit
  * optional autosaving to a live save file (leaving any clean starting save untouched)
"""
import argparse, heapq, json, logging, os, shutil, signal, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from olbridge import Bridge, BridgeError

DEFAULT_DATA_DIR = os.environ.get("OPENLOCO_PLAYER_DATA_DIR", "./openloco-player-data")
NONE = 65535
PLAT = 5            # platform length in tiles for dual termini (Century + 2 cars is ~4.5 tiles)

DIRS = [(-1, 0), (0, 1), (1, 0), (0, -1)]     # rotation r -> tile step (OpenLoco kRotationOffset / 32)

def rot(x, y, r):
    return [(x, y), (y, -x), (-x, -y), (-y, x)][r & 3]

# piece id -> (occupied tiles (unrotated), next-start offset (unrotated), rotation delta, dz small-z, kind)
TRACK_PIECES = {
    0: ([(0, 0)], (-1, 0), 0, 0, "straight"),
    4: ([(0, 0), (0, -1), (-1, 0), (-1, -1)], (-1, -2), 3, 0, "curve"),
    5: ([(0, 0), (0, 1), (-1, 0), (-1, 1)], (-1, 2), 1, 0, "curve"),
    14: ([(0, 0), (-1, 0)], (-2, 0), 0, 4, "slope"),
    15: ([(0, 0), (-1, 0)], (-2, 0), 0, -4, "slope"),
}
ROAD_PIECES = {
    0: ([(0, 0)], (-1, 0), 0, 0, "straight"),
    1: ([(0, 0)], (0, -1), 3, 0, "curve"),
    2: ([(0, 0)], (0, 1), 1, 0, "curve"),
    5: ([(0, 0), (-1, 0)], (-2, 0), 0, 4, "slope"),
    6: ([(0, 0), (-1, 0)], (-2, 0), 0, -4, "slope"),
    7: ([(0, 0)], (-1, 0), 0, 4, "steep"),
    8: ([(0, 0)], (-1, 0), 0, -4, "steep"),
}
F_TRACK, F_ROAD, F_STATION, F_BUILDING, F_INDUSTRY, F_TREE, F_WALL = 1, 2, 4, 8, 16, 32, 64

log = logging.getLogger("rules")


def cheb(a, b):
    return max(abs(a[0] - b[0]), abs(a[1] - b[1]))


class Area:
    def __init__(self, b, x0, y0, x1, y1):
        x0, y0 = max(1, x0), max(1, y0)
        x1, y1 = min(382, x1), min(382, y1)
        a = b.area(x0, y0, x1, y1)
        self.x0, self.y0, self.rows = a["x0"], a["y0"], a["rows"]
        self.x1, self.y1 = self.x0 + len(self.rows[0]) - 1, self.y0 + len(self.rows) - 1

    def get(self, x, y):
        if x < self.x0 or y < self.y0 or x > self.x1 or y > self.y1:
            return None
        return self.rows[y - self.y0][x - self.x0]


class Player:
    def __init__(self, args):
        self.args = args
        self.state_path = args.state
        self.status_path = args.status
        self.live_save = args.save
        self.clean_save = args.clean_save
        self.b = Bridge(path=args.socket, timeout=300)
        self.st = self.load_state()
        self.stop = False
        self.dry_cache = {}

    # ------------------------------------------------------------------ state
    def load_state(self):
        if os.path.exists(self.state_path):
            with open(self.state_path) as f:
                return json.load(f)
        return {"hubs": {}, "lines": [], "feeders": [], "air": [], "failed": {}, "unused": {},
                "lastSaveDay": 0, "lastManageDay": 0, "lastExpandDay": 0, "stall": {}, "events": []}

    def save_state(self):
        os.makedirs(os.path.dirname(os.path.abspath(self.state_path)), exist_ok=True)
        tmp = self.state_path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.st, f, indent=1)
        os.replace(tmp, self.state_path)

    def event(self, msg):
        log.info(msg)
        self.st["events"] = (self.st["events"] + ["%s %s" % (self.datestr(), msg)])[-200:]

    def datestr(self):
        try:
            d = self.info["date"]
            return "%04d-%02d-%02d" % (d["year"], d["month"] + 1, d["day"])
        except Exception:
            return "?"

    # ------------------------------------------------------------------ helpers
    def do(self, cmd, **args):
        r = self.b.do(cmd, **args)
        if not r.get("ok"):
            log.debug("FAIL %s %s -> %s", cmd, args, r.get("error"))
        return r

    def batch_do(self, reqs):
        """reqs: list of (cmd, args, dry). Returns list of replies (one frame)."""
        out = []
        for i in range(0, len(reqs), 64):
            chunk = reqs[i:i + 64]
            r = self.b.call("batch", reqs=[{"op": "do", "cmd": c, "args": a, "dry": d} for c, a, d in chunk])
            out.extend(r.get("results", [{"ok": False}] * len(chunk)))
        return out

    def refresh(self):
        self.info = self.b.info()
        self.year = self.info["date"]["year"]
        self.day = self.info["dayCount"]
        self.me = self.info["controllingCompany"]
        self.co = next(c for c in self.b.companies() if c["id"] == self.me)
        self.towns = {t["id"]: t for t in self.b.towns()}
        self.stations = {s["id"]: s for s in self.b.stations(owner=self.me)}
        self.vehicles = {v["id"]: v for v in self.b.vehicles(owner=self.me)}

    def load_objects(self):
        self.objs = {k: self.b.objects(k) for k in ("vehicle", "track", "road", "trainStation", "roadStation", "airport", "bridge", "cargo")}
        self.pax = next(c["id"] for c in self.objs["cargo"] if c["name"].lower().startswith("passenger"))
        self.trk = self.objs["track"][0]["id"]
        rs = [r for r in self.objs["road"] if r["name"] == "Road"] or self.objs["road"]
        self.road = rs[0]["id"]
        ts = sorted(self.objs["trainStation"], key=lambda s: -s.get("designed", 0))
        self.trainStationObj = ts
        self.busStops = [s for s in self.objs["roadStation"] if "stop" in s["name"].lower()] or self.objs["roadStation"]
        self.bridges = {o["id"]: o for o in self.objs["bridge"]}
        self.vobj = {v["id"]: v for v in self.objs["vehicle"]}
        sigs = self.b.objects("trackSignal")
        pref = [o for o in sigs if "colour" in o["name"].lower()] or sigs
        self.signalObj = pref[0]["id"] if pref else 0

    def available(self, v):
        return v["designed"] <= self.year and (v["obsolete"] == 0 or v["obsolete"] > self.year)

    def carries_pax(self, v):
        return v["maxCargo"][0] > 0 and (v["cargoCategories"][0] >> self.pax) & 1

    def bridge_speed(self, bid):
        s = self.bridges[bid]["maxSpeed"]
        return 10 ** 6 if s in (-1, 0xFFFF) else s

    def bridge_order(self):
        ok = [o for o in self.objs["bridge"] if o["designed"] <= self.year]
        return [o["id"] for o in sorted(ok, key=lambda o: (-self.bridge_speed(o["id"]), o.get("costFactor", 0)))]

    PIECE_FLAGS = {"straight": 0, "curve": 1 << 5, "slope": 1 << 0,                          # OpenLoco CommonTraitFlags
                   "rstraight": 0, "rcurve": 1 << 4, "rslope": 1 << 0, "rsteep": 1 << 1}

    def bridges_for(self, pk):
        # bridges whose disabledTrackCfg allows this piece kind, fastest first (never the 15 mph wooden one if avoidable)
        f = self.PIECE_FLAGS.get(pk, 0)
        ok = [b for b in self.bridge_order() if not (self.bridges[b].get("disabledTrackCfg", 0) & f)]
        fast = [b for b in ok if self.bridge_speed(b) >= 40]
        return (fast or ok)[:2]

    def borrow_for(self, need):
        self.co = next(c for c in self.b.companies() if c["id"] == self.me)
        if self.co["cash"] >= need:
            return True
        want = min(self.co["maxLoan"], self.co["loan"] + (need - self.co["cash"]) + 20000)
        want = (want // 1000) * 1000
        if want > self.co["loan"]:
            self.do("changeLoan", loan=want)
            self.co = next(c for c in self.b.companies() if c["id"] == self.me)
        return self.co["cash"] >= need

    def repay(self):
        c = self.co
        cands = self.train_candidates()
        reserve = max(90000, (min(self.consist_cost(x) for x in cands) + 60000) if cands else 90000)
        if c["loan"] > 0 and c["cash"] > reserve:
            new = max(0, c["loan"] - (c["cash"] - (reserve - 30000)))
            new = (new // 1000) * 1000
            if new < c["loan"] and self.do("changeLoan", loan=new).get("ok"):
                self.event("repaid loan to %d" % new)

    # ------------------------------------------------------------------ rolling stock choice
    def best_train(self, electrified=False):
        rail = [v for v in self.objs["vehicle"] if v["mode"] == 0 and v["type"] == 0 and v["trackType"] == self.trk and self.available(v)]
        def extras_ok(v):
            return electrified or not v.get("requiredTrackExtras")
        mus = [v for v in rail if v["power"] > 0 and self.carries_pax(v) and extras_ok(v)]
        if mus:      # DMU / EMU trainset preferred
            mu = max(mus, key=lambda v: (v["speed"], v["maxCargo"][0]))
            return {"kind": "mu", "head": mu["id"], "cars": [mu["id"]], "speed": mu["speed"]}
        locos = [v for v in rail if v["power"] > 0 and v["maxCargo"][0] == 0 and extras_ok(v)]
        cars = [v for v in rail if v["power"] == 0 and self.carries_pax(v)]
        if not locos or not cars:
            return None
        loco = max(locos, key=lambda v: (v["speed"], v["power"]))
        car = max(cars, key=lambda v: (v["maxCargo"][0] * min(v["speed"] or 999, loco["speed"]), v["designed"]))
        return {"kind": "loco", "head": loco["id"], "cars": [car["id"]] * 2, "speed": loco["speed"]}

    def best_bus(self):
        buses = [v for v in self.objs["vehicle"] if v["type"] == 1 and v.get("trackType") in (self.road, 255, -1, None) and self.carries_pax(v) and self.available(v)]
        buses = buses or [v for v in self.objs["vehicle"] if v["type"] == 1 and self.carries_pax(v) and self.available(v)]
        return max(buses, key=lambda v: (v["speed"] * v["maxCargo"][0], v["designed"])) if buses else None

    def best_plane(self, budget):
        planes = [v for v in self.objs["vehicle"] if v["type"] == 4 and self.carries_pax(v) and self.available(v)]
        planes = [v for v in planes if v.get("costIndex") is not None]
        return max(planes, key=lambda v: (v["speed"] * v["maxCargo"][0])) if planes else None

    def obj_cost(self, oid):
        """Purchase price of a vehicle object at current inflation (dry run; None if unknown)."""
        r = self.b.do("vehicleCreate", dry=True, vehicleObjectId=oid)
        if r.get("ok"):
            return r.get("cost")
        car = next((c for c in self.objs["vehicle"] if c["id"] == 68), None)
        rc = self.b.do("vehicleCreate", dry=True, vehicleObjectId=68)
        o = self.vobj.get(oid)
        if rc.get("ok") and car and o and car.get("costFactor"):
            return int(rc["cost"] * o["costFactor"] / car["costFactor"] * 1.02)
        return None

    def consist_cost(self, spec):
        ids = [spec["head"]] + list(spec["cars"][1:] if spec["kind"] == "mu" else spec["cars"])
        tot = 0
        for i in ids:
            c = self.obj_cost(i)
            if c is None:
                return 600000
            tot += c
        return tot

    def train_candidates(self):
        """Valid passenger consists for the current year and track, best first: DMU/EMU trainsets with passenger
        capacity first, then locos (fastest first) + 2 passenger cars. Electric stock needing overhead wires is skipped."""
        rail = [v for v in self.objs["vehicle"] if v["mode"] == 0 and v["type"] == 0 and v["trackType"] == self.trk and self.available(v)]
        out = []
        for mu in sorted([v for v in rail if v["power"] > 0 and self.carries_pax(v) and not v.get("requiredTrackExtras")],
                         key=lambda v: (-v["speed"], -v["maxCargo"][0])):
            out.append({"kind": "mu", "head": mu["id"], "cars": [mu["id"]], "speed": mu["speed"]})
        cars = [v for v in rail if v["power"] == 0 and self.carries_pax(v)]
        for loco in sorted([v for v in rail if v["power"] > 0 and v["maxCargo"][0] == 0 and not v.get("requiredTrackExtras")],
                           key=lambda v: (-v["speed"], -v["power"])):
            # only cars this loco can actually haul (e.g. the Electra-Star carriage only couples to its own power car)
            fit = [c for c in cars if (not c.get("compatibleVehicles") or loco["id"] in c["compatibleVehicles"])
                   and (not loco.get("compatibleVehicles") or c["id"] in loco["compatibleVehicles"])]
            if not fit:
                continue
            car = max(fit, key=lambda v: (v["maxCargo"][0] * min(v["speed"] or 999, loco["speed"]), v["designed"]))
            out.append({"kind": "loco", "head": loco["id"], "cars": [car["id"]] * 2, "speed": loco["speed"]})
        return out

    def buy_consist(self, spec):
        r = self.do("vehicleCreate", vehicleObjectId=spec["head"])
        if not r.get("ok"):
            self.lastBuyError = "%s: %s" % (self.vobj.get(spec["head"], {}).get("name"), r.get("error"))
            return None, 0
        head, cost = r["last"]["vehicle"], r["cost"]
        want = spec["cars"][1:] if spec["kind"] == "mu" else spec["cars"]
        got = 0
        for c in want:
            rr = self.do("vehicleCreate", vehicleObjectId=c, attachTo=head)
            if rr.get("ok"):
                cost += rr["cost"]
                got += 1
            else:
                self.event("  could not attach %s to %d: %s" % (self.vobj.get(c, {}).get("name"), head, rr.get("error")))
        if want and got == 0 and spec["kind"] != "mu":
            self.event("  train %d has no passenger cars - selling it" % head)
            self.do("vehicleSell", vehicle=head)
            self.lastBuyError = "no cars could be attached"
            return None, 0
        return head, cost

    def buy_train_any(self):
        """Buy the best valid consist that can be afforded (borrowing as needed). Returns (head, cost, spec)."""
        errors = []
        for spec in self.train_candidates():
            need = self.consist_cost(spec) + 20000
            if not self.borrow_for(need):
                errors.append("%s: need %d, available %d" % (self.vobj[spec["head"]]["name"], need, self.co["cash"]))
                continue
            self.lastBuyError = None
            head, cost = self.buy_consist(spec)
            if head is not None:
                return head, cost, spec
            errors.append(self.lastBuyError or "unknown")
        self.event("  could not buy train: " + ("; ".join(str(e) for e in errors) or "no valid passenger train available this year"))
        return None, 0, None

    def add_orders(self, head, stations):
        for s in stations:
            v = next(x for x in self.b.vehicles(owner=self.me) if x["id"] == head)
            self.do("vehicleOrderInsert", vehicle=head, orderOffset=v["sizeOfOrderTable"] - 1, order="stopAt", station=s)

    # ------------------------------------------------------------------ station helpers
    def town_of_station(self, sid):
        s = self.stations.get(sid)
        return s["town"] if s else None

    def hub_tiles(self, sid):
        s = self.stations.get(sid)
        return [(p[0] // 32, p[1] // 32) for p in s["tiles"]] if s else []

    def hub_center(self, sid):
        s = self.stations[sid]
        return (s["x"] // 32, s["y"] // 32)

    def remove_station_tiles(self, sid):
        """Remove every station element of our station sid (used for closing unused stations / rollback)."""
        s = self.stations.get(sid)
        if not s:
            return
        for p in s["tiles"]:
            tx, ty = p[0] // 32, p[1] // 32
            for e in self.b.tile(tx, ty):
                if e["type"] == "track" and e.get("hasStation") and e["owner"] == self.me:
                    so = next((x for x in self.b.tile(tx, ty) if x["type"] == "station"), None)
                    self.do("removeTrainStation", tx=tx, ty=ty, baseZ=e["baseZ"], rotation=e["rotation"], trackId=e["trackId"],
                            index=e["sequenceIndex"], type=so["objectId"] if so else 0)
                elif e["type"] == "road" and e.get("hasStation"):
                    self.do("removeRoadStation", tx=tx, ty=ty, baseZ=e["baseZ"], rotation=e["rotation"], roadId=e["roadId"],
                            index=e["sequenceIndex"], roadObjectId=e["roadObjectId"])
                elif e["type"] == "station" and e.get("stationType") == 2:
                    self.do("removeAirport", tx=tx, ty=ty, baseZ=e["baseZ"])

    # ------------------------------------------------------------------ rail platform siting
    def find_platform(self, town, toward, hub=None, length=4):
        c = self.find_platforms(town, toward, hub, length)
        return c[0] if c else None

    def find_platforms(self, town, toward, hub=None, length=4, top=4):
        """Flat straight run of length tiles near the town centre (or within 2 tiles of hub tiles),
        oriented so its open (outer) end faces 'toward'. Returns dict or None."""
        cx, cy = town["tileX"], town["tileY"]
        A = Area(self.b, cx - 12, cy - 12, cx + 12, cy + 12)
        htiles = self.hub_tiles(hub) if hub is not None else []
        hc = self.hub_center(hub) if hub is not None else None
        dxT, dyT = toward[0] - cx, toward[1] - cy
        prefs = []
        for d in range(4):
            sx, sy = DIRS[d]
            align = sx * dxT + sy * dyT
            prefs.append((align, d))
        found = []
        for align, d in prefs:
            if align < 0 and hub is None:
                continue
            sx, sy = DIRS[d]
            for ty in range(cy - 10, cy + 11):
                for tx in range(cx - 10, cx + 11):
                    tiles = [(tx + i * sx, ty + i * sy) for i in range(length)]
                    cells = [A.get(x, y) for x, y in tiles]
                    if any(c is None for c in cells):
                        continue
                    z = cells[0][0]
                    if not all(c[0] == z and c[1] == 0 and c[2] == 0 and (c[3] & ~F_TREE) == 0 for c in cells):
                        continue
                    outer = (tiles[-1][0] + sx, tiles[-1][1] + sy)
                    blocked = False
                    corridor = 0
                    for k in range(1, 5):
                        oc = A.get(tiles[-1][0] + sx * k, tiles[-1][1] + sy * k)
                        if oc is None:
                            blocked = True
                            break
                        bad = oc[2] or (oc[3] & (F_BUILDING | F_INDUSTRY | F_STATION | F_TRACK))
                        if bad and k <= 2:
                            blocked = True
                            break
                        corridor += 1 if bad else 0
                    if blocked:
                        continue
                    back = (tx - sx, ty - sy)
                    mid = tiles[length // 2]
                    dc = max(abs(mid[0] - cx), abs(mid[1] - cy))
                    if hub is not None:
                        if min(cheb(t, h) for t in tiles for h in htiles) > 2:
                            continue
                        if max(cheb(t, hc) for t in tiles) > 7:
                            continue
                        if min(cheb(t, h) for t in tiles for h in htiles) < 1:
                            continue
                    else:
                        if dc > 8 or dc < 2:
                            continue
                    score = dc * 3 - align / max(1, abs(dxT) + abs(dyT)) * 6 + corridor * 4
                    found.append((score, {"tiles": tiles, "z": z, "dir": d, "outer": outer}))
        found.sort(key=lambda f: f[0])
        out = []
        for s, f in found:      # keep spatially distinct candidates
            if all(cheb(f["tiles"][0], o["tiles"][0]) >= 3 or f["dir"] != o["dir"] for o in out):
                out.append(f)
            if len(out) >= top:
                break
        return out

    def build_platform(self, plat, town_id):
        """Build the straight track + station on the tiles. Returns station id or None (rolled back)."""
        d, z = plat["dir"], plat["z"]
        built_track, sid, ok = [], None, True
        for x, y in plat["tiles"]:
            r = self.do("createTrack", tx=x, ty=y, baseZ=z, rotation=d, trackId=0, trackObjectId=self.trk)
            if not r.get("ok"):
                ok = False
                break
            built_track.append((x, y))
        stn_tiles = []
        if ok:
            for x, y in plat["tiles"]:
                r = None
                for so in self.trainStationObj:
                    r = self.do("createTrainStation", tx=x, ty=y, baseZ=z, rotation=d, trackId=0, index=0, trackObjectId=self.trk, type=so["id"])
                    if r.get("ok"):
                        break
                if not r.get("ok"):
                    ok = False
                    break
                stn_tiles.append((x, y, so["id"]))
                st = r["last"]["station"]
                if st != NONE:
                    if sid is None:
                        sid = st
                    elif st != sid:
                        ok = False
                        break
        if ok and sid is not None:
            self.stations = {s["id"]: s for s in self.b.stations(owner=self.me)}
            return sid
        for x, y, so in stn_tiles:
            self.do("removeTrainStation", tx=x, ty=y, baseZ=z, rotation=d, trackId=0, index=0, type=so)
        for x, y in built_track:
            self.do("removeTrack", tx=x, ty=y, baseZ=z, rotation=d, trackId=0, index=0, trackObjectId=self.trk)
        return None

    def remove_platform(self, plat):
        d, z = plat["dir"], plat["z"]
        for x, y in plat["tiles"]:
            for so in self.trainStationObj:
                if self.do("removeTrainStation", tx=x, ty=y, baseZ=z, rotation=d, trackId=0, index=0, type=so["id"]).get("ok"):
                    break
            self.do("removeTrack", tx=x, ty=y, baseZ=z, rotation=d, trackId=0, index=0, trackObjectId=self.trk)

    # ------------------------------------------------------------------ dual-platform terminus with crossover + signals
    # Layout (forward = away from the buffers, i = tile index along the platform road):
    #   road A: i0-i4 platform (5 tiles: a Century + 2 cars is ~4.5 tiles), i5 plain track with a two-way signal,
    #           i6-i8 plain track, mainline continues at i9
    #   road B (beside A): i0-i4 platform, i5 plain track with a two-way signal, then an S-bend (crossover) from
    #           B i6 that lands on A i7/i8 (junction) and joins the mainline at A i9.
    # Both platform roads are their own signal blocks; the single-track mainline between the two termini is one
    # block, so at most one train is on it, and each terminus always has a free platform for the arriving train
    # (max 2 trains per line) -> no head-on meetings, no deadlock.
    def terminus_rows(self, x0, y0, d, side_sign):
        fx, fy = DIRS[d]
        sx, sy = rot(0, side_sign, d)
        rowA = [(x0 + i * fx, y0 + i * fy) for i in range(PLAT + 4)]
        rowB = [(x + sx, y + sy) for x, y in rowA[:PLAT + 3]]
        sbend = 12 if side_sign == 1 else 13      # S-bend from B shifting back toward A
        return rowA, rowB, sbend

    def find_termini(self, town, toward, hub=None, top=4):
        cx, cy = town["tileX"], town["tileY"]
        A = Area(self.b, cx - 14, cy - 14, cx + 14, cy + 14)
        htiles = self.hub_tiles(hub) if hub is not None else []
        hc = self.hub_center(hub) if hub is not None else None
        dxT, dyT = toward[0] - cx, toward[1] - cy
        found = []
        for d in range(4):
            fx, fy = DIRS[d]
            align = fx * dxT + fy * dyT
            if align < 0 and hub is None:
                continue
            for side_sign in (1, -1):
                for ty in range(cy - 10, cy + 11):
                    for tx in range(cx - 10, cx + 11):
                        rowA, rowB, sb = self.terminus_rows(tx, ty, d, side_sign)
                        cells = [A.get(*t) for t in rowA + rowB]
                        if any(c is None for c in cells):
                            continue
                        z = cells[0][0]
                        if not all(c[0] == z and c[1] == 0 and c[2] == 0 and (c[3] & ~F_TREE) == 0 for c in cells):
                            continue
                        blocked, corridor = False, 0
                        for k in range(PLAT + 4, PLAT + 8):
                            oc = A.get(tx + k * fx, ty + k * fy)
                            if oc is None:
                                blocked = True
                                break
                            bad = oc[2] or (oc[3] & (F_BUILDING | F_INDUSTRY | F_STATION | F_TRACK))
                            if bad and k <= PLAT + 5:
                                blocked = True
                                break
                            corridor += 1 if bad else 0
                        if blocked:
                            continue
                        plat = rowA[:PLAT] + rowB[:PLAT]
                        dc = max(abs(rowA[2][0] - cx), abs(rowA[2][1] - cy))
                        if hub is not None:
                            md = min(cheb(t, h) for t in plat for h in htiles)
                            if md > 2 or max(cheb(t, hc) for t in plat) > 7:
                                continue
                        elif dc > 8 or dc < 2:
                            continue
                        score = dc * 3 - align / max(1, abs(dxT) + abs(dyT)) * 6 + corridor * 4
                        found.append((score, {"layout": "dual", "tiles": rowA[:PLAT], "tilesB": rowB[:PLAT], "rowA": rowA, "rowB": rowB,
                                              "z": z, "dir": d, "sbend": sb, "outer": (tx + (PLAT + 4) * fx, ty + (PLAT + 4) * fy), "all": rowA + rowB}))
        found.sort(key=lambda f: f[0])
        out = []
        for sc, f in found:
            if all(cheb(f["rowA"][0], o["rowA"][0]) >= 3 or f["dir"] != o["dir"] for o in out):
                out.append(f)
            if len(out) >= top:
                break
        return out

    def build_terminus(self, plan, existing_rowA=False, expect_sid=None):
        """Build platforms, crossover S-bend and two-way signals. Returns station id, or None after full rollback."""
        d, z = plan["dir"], plan["z"]
        done = []
        def tr(x, y, pid=0):
            return dict(tx=x, ty=y, baseZ=z, rotation=d, trackId=pid, index=0, trackObjectId=self.trk)
        def act(cmd, undo, a):
            r = self.do(cmd, **a)
            if r.get("ok"):
                done.append((undo, a))
            return r
        ok, sid = True, expect_sid
        tiles = ([] if existing_rowA else [tuple(t) for t in plan["rowA"]]) + [tuple(t) for t in plan["rowB"][:PLAT + 1]]
        for x, y in tiles:
            if not act("createTrack", "removeTrack", tr(x, y)).get("ok"):
                ok = False
                break
        if ok:
            bx, by = plan["rowB"][PLAT + 1]
            r = act("createTrack", "removeTrack", tr(bx, by, plan["sbend"]))
            if not r.get("ok"):
                self.event("  crossover S-bend failed: %s" % r.get("error"))
                ok = False
        if ok:
            stiles = ([tuple(plan["tiles"][-1])] if existing_rowA else [tuple(t) for t in plan["tiles"]]) + [tuple(t) for t in plan["tilesB"]]
            for x, y in stiles:
                r = {}
                for so in self.trainStationObj:
                    a = dict(tx=x, ty=y, baseZ=z, rotation=d, trackId=0, index=0, trackObjectId=self.trk, type=so["id"])
                    r = act("createTrainStation", "removeTrainStation", a)
                    if r.get("ok"):
                        break
                if not r.get("ok"):
                    ok = False
                    break
                st = r["last"]["station"]
                if st != NONE:
                    if sid is None:
                        sid = st
                    elif st != sid:
                        self.event("  platform joined station %d instead of %d" % (st, sid))
                        ok = False
                        break
        if ok:
            for x, y in (plan["rowA"][PLAT], plan["rowB"][PLAT]):
                a = dict(tx=x, ty=y, baseZ=z, rotation=d, trackId=0, index=0, type=self.signalObj, trackObjectId=self.trk, sides=0xC000)
                r = act("createSignal", "removeSignal", a)
                if not r.get("ok"):
                    self.event("  signal at (%d,%d) failed: %s" % (x, y, r.get("error")))
                    ok = False
                    break
        if ok and sid is not None:
            self.stations = {s["id"]: s for s in self.b.stations(owner=self.me)}
            return sid
        for undo, a in reversed(done):
            self.do(undo, **a)
        return None

    def remove_terminus(self, plan):
        d, z = plan["dir"], plan["z"]
        for x, y in (plan["rowA"][PLAT], plan["rowB"][PLAT]):
            self.do("removeSignal", tx=x, ty=y, baseZ=z, rotation=d, trackId=0, index=0, trackObjectId=self.trk, sides=0xC000)
        bx, by = plan["rowB"][PLAT + 1]
        self.do("removeTrack", tx=bx, ty=by, baseZ=z, rotation=d, trackId=plan["sbend"], index=0, trackObjectId=self.trk)
        for x, y in plan["tiles"] + plan["tilesB"]:
            for so in self.trainStationObj:
                if self.do("removeTrainStation", tx=x, ty=y, baseZ=z, rotation=d, trackId=0, index=0, type=so["id"]).get("ok"):
                    break
        for x, y in plan["rowA"] + plan["rowB"][:PLAT + 1]:
            self.do("removeTrack", tx=x, ty=y, baseZ=z, rotation=d, trackId=0, index=0, trackObjectId=self.trk)

    def remove_any_terminus(self, plan):
        if plan.get("layout") == "dual":
            self.remove_terminus(plan)
        else:
            self.remove_platform(plan)

    def upgrade_line(self, line):
        """Convert an existing single-platform line to dual-platform termini (crossover + signals) if both ends allow it."""
        plans = []
        for end in (0, 1):
            p = line["platforms"][end]
            if p.get("layout") == "dual":
                plans.append(None)
                continue
            d, z = p["dir"], p["z"]
            fx, fy = DIRS[d]
            x0, y0 = p["tiles"][0]
            pieces = {(q[1], q[2]): q for q in line["pieces"]}
            rowA0 = [(x0 + i * fx, y0 + i * fy) for i in range(PLAT + 4)]
            ok_main = len(p["tiles"]) == PLAT - 1 and all((t in pieces and pieces[t][0] == 0 and pieces[t][5] is None and pieces[t][3] == z) for t in rowA0[PLAT - 1:PLAT + 4])
            if not ok_main:
                return "end %d: the first %d tiles past the platform are not plain straight track" % (end, PLAT + 1)
            A = Area(self.b, min(t[0] for t in rowA0) - 2, min(t[1] for t in rowA0) - 2, max(t[0] for t in rowA0) + 2, max(t[1] for t in rowA0) + 2)
            chosen = None
            for side_sign in (1, -1):
                rowA, rowB, sb = self.terminus_rows(x0, y0, d, side_sign)
                cells = [A.get(*t) for t in rowB]
                if all(c and c[0] == z and c[1] == 0 and c[2] == 0 and (c[3] & ~F_TREE) == 0 for c in cells):
                    chosen = {"layout": "dual", "tiles": rowA[:PLAT], "tilesB": rowB[:PLAT], "rowA": rowA, "rowB": rowB, "z": z, "dir": d,
                              "sbend": sb, "outer": rowA0[PLAT + 3], "all": rowA + rowB}
                    break
            if not chosen:
                return "end %d: no free flat strip beside the platform for a second platform road" % end
            plans.append(chosen)
        for end, plan in enumerate(plans):
            if plan is None:
                continue
            sid = self.build_terminus(plan, existing_rowA=True, expect_sid=line["stations"][end])
            if sid is None:
                return "end %d: build failed (rolled back)" % end
            line["platforms"][end] = plan
        line["layout"] = "dual"
        return None

    # ------------------------------------------------------------------ generic A* (track or road)
    def astar(self, start, goal, area, kind="track", max_nodes=6000, forbid=frozenset()):
        pieces = TRACK_PIECES if kind == "track" else ROAD_PIECES
        cmd = "createTrack" if kind == "track" else "createRoad"
        obj_key = "trackObjectId" if kind == "track" else "roadObjectId"
        obj_id = self.trk if kind == "track" else self.road
        bridges = self.bridge_order()[:2]
        gx, gy, gz, gd = goal

        def h(s):
            dist = abs(s[0] - gx) + abs(s[1] - gy)
            return 10 * dist + 3 * abs(s[2] - gz) + (0 if s[3] == gd else 8)

        start_n = tuple(start)
        openq = [(h(start_n), 0, start_n)]
        g = {start_n: 0}
        parent = {start_n: None}
        closed = set()
        expanded = 0
        tick = 0

        def path_tiles(n):
            occ = set()
            while parent.get(n):
                pn, mv = parent[n]
                occ.update(mv[6])
                n = pn
            return occ

        while openq and expanded < max_nodes:
            batch = []
            while openq and len(batch) < 8:
                f, _, n = heapq.heappop(openq)
                if n in closed:
                    continue
                if n == tuple(goal):
                    return self.reconstruct(parent, n)
                closed.add(n)
                batch.append(n)
            if not batch:
                break
            expanded += len(batch)
            cands = []
            for n in batch:
                x, y, z, d = n
                occ = path_tiles(n)
                for pid, (tiles, end, rdelta, dz, pk) in pieces.items():
                    rt = [(x + rot(tx, ty, d)[0], y + rot(tx, ty, d)[1]) for tx, ty in tiles]
                    if any(t in occ or t in forbid for t in rt):
                        continue
                    cells = [area.get(*t) for t in rt]
                    if any(c is None for c in cells):
                        continue
                    ex, ey = rot(end[0], end[1], d)
                    nxt = (x + ex, y + ey, z + dz, (d + rdelta) % 4)
                    if nxt in closed:
                        continue
                    plain_ok = all(c[2] == 0 and (c[3] & (F_TRACK | F_STATION | F_BUILDING | F_INDUSTRY | F_WALL)) == 0 for c in cells)
                    if kind == "track" and any(c[3] & F_ROAD for c in cells) and pk != "straight":
                        plain_ok = False
                    if kind == "road" and any(c[3] & F_ROAD for c in cells):
                        plain_ok = plain_ok and pk == "straight"
                    if plain_ok:
                        a = {"tx": x, "ty": y, "baseZ": z, "rotation": d, obj_key: obj_id}
                        a["trackId" if kind == "track" else "roadId"] = pid
                        cands.append((n, (pid, x, y, z, d, None, rt, pk), nxt, a))
                    if True:
                        lowz = min(z, z + dz)
                        if any(c[0] < lowz + (4 if c[1] else 0) for c in cells) and all((c[3] & (F_STATION | F_BUILDING | F_INDUSTRY)) == 0 for c in cells):
                            for bid in self.bridges_for(pk if kind == "track" else "r" + pk):
                                a = {"tx": x, "ty": y, "baseZ": z, "rotation": d, obj_key: obj_id, "bridge": bid}
                                a["trackId" if kind == "track" else "roadId"] = pid
                                cands.append((n, (pid, x, y, z, d, bid, rt, "bridge"), nxt, a))
            todo = []
            for i, cd in enumerate(cands):
                key = (cmd, json.dumps(cd[3], sort_keys=True))
                if key not in self.dry_cache:
                    todo.append((i, key))
            if todo:
                res = self.batch_do([(cmd, cands[i][3], True) for i, _ in todo])
                for (i, key), r in zip(todo, res):
                    self.dry_cache[key] = (bool(r.get("ok")), r.get("cost", 0))
            for n, mv, nxt, a in cands:
                ok, cost = self.dry_cache[(cmd, json.dumps(a, sort_keys=True))]
                if not ok:
                    continue
                pk = mv[7]
                step = 10 * len(mv[6]) + cost / 300.0 + {"straight": 0, "curve": 8, "slope": 6, "steep": 6, "bridge": 14}[pk]
                ng = g[n] + step
                if ng < g.get(nxt, 1e18):
                    g[nxt] = ng
                    parent[nxt] = (n, mv)
                    tick += 1
                    heapq.heappush(openq, (ng + 1.3 * h(nxt), tick, nxt))
        log.info("A* %s failed after %d nodes", kind, expanded)
        return None

    def reconstruct(self, parent, n):
        moves = []
        while parent.get(n):
            pn, mv = parent[n]
            moves.append(mv)
            n = pn
        moves.reverse()
        return [list(m[:6]) for m in moves]

    def build_path(self, path, kind="track"):
        cmd = "createTrack" if kind == "track" else "createRoad"
        built, cost = [], 0
        for pid, x, y, z, d, bid in path:
            a = {"tx": x, "ty": y, "baseZ": z, "rotation": d}
            if kind == "track":
                a.update(trackId=pid, trackObjectId=self.trk)
            else:
                a.update(roadId=pid, roadObjectId=self.road)
            if bid is not None:
                a["bridge"] = bid
            r = self.do(cmd, **a)
            if not r.get("ok"):
                if kind == "road" and pid == 0:
                    # the tile may already carry a road (we joined the town network): that's fine
                    continue
                self.unbuild_path(built, kind)
                return None, 0
            built.append([pid, x, y, z, d, bid])
            cost += r.get("cost", 0)
        return built, cost

    def unbuild_path(self, built, kind="track"):
        for pid, x, y, z, d, bid in reversed(built):
            if kind == "track":
                self.do("removeTrack", tx=x, ty=y, baseZ=z, rotation=d, trackId=pid, index=0, trackObjectId=self.trk)
            else:
                self.do("removeRoad", tx=x, ty=y, baseZ=z, rotation=d, roadId=pid, index=0, roadObjectId=self.road)

    # ------------------------------------------------------------------ rail line
    def line_count(self, tid):
        return sum(1 for l in self.st["lines"] if tid in l["towns"])

    def choose_pair(self):
        towns = list(self.towns.values())
        net = {t for l in self.st["lines"] for t in l["towns"]}
        best = None
        for a in towns:
            for b in towns:
                if a["id"] >= b["id"]:
                    continue
                key = "%d-%d" % (a["id"], b["id"])
                if key in self.st["failed"] or any(set(l["towns"]) == {a["id"], b["id"]} for l in self.st["lines"]):
                    continue
                if self.line_count(a["id"]) >= 3 or self.line_count(b["id"]) >= 3:
                    continue
                dist = abs(a["tileX"] - b["tileX"]) + abs(a["tileY"] - b["tileY"])
                if dist < 20 or dist > 60:
                    continue
                if min(a["population"], b["population"]) < 150:
                    continue
                score = (a["population"] + b["population"]) * (1.0 - abs(dist - 38) / 60.0)
                if sorted([a["id"], b["id"]]) in self.st.get("rebuild", []):
                    score *= 3
                ina, inb = a["id"] in net, b["id"] in net
                if net:
                    if ina and inb:
                        score *= 0.4
                    elif ina or inb:
                        score *= 1.5        # grow the network: transfers at the shared hub
                if best is None or score > best[0]:
                    best = (score, a, b, dist)
        return best

    def build_rail_line(self):
        pick = self.choose_pair()
        if not pick:
            return False
        _, A, B, dist = pick
        key = "%d-%d" % (A["id"], B["id"])
        spec = self.best_train()
        if not spec:
            return False
        self.event("planning rail line %s <-> %s (%d tiles, pops %d/%d)" % (A["name"], B["name"], dist, A["population"], B["population"]))
        hubA = self.st["hubs"].get(str(A["id"]))
        hubB = self.st["hubs"].get(str(B["id"]))
        if hubA is not None and hubA not in self.stations:
            hubA = None
        if hubB is not None and hubB not in self.stations:
            hubB = None
        candA = self.find_termini(A, (B["tileX"], B["tileY"]), hubA)
        candB = self.find_termini(B, (A["tileX"], A["tileY"]), hubB)
        if not candA or not candB:
            self.event("  no platform site (%d %d) - skipping pair" % (len(candA), len(candB)))
            self.st["failed"][key] = self.day
            return False
        est = 900 * dist * 1.6 + 60000
        if not self.borrow_for(int(est + 200000)):
            self.event("  not enough funds yet")
            return False
        t0 = time.time()
        found = None
        combos = sorted([(i + j, i, j) for i in range(len(candA)) for j in range(len(candB))])[:6]
        for _, i, j in combos:
            pA, pB = candA[i], candB[j]
            ax0 = min(pA["outer"][0], pB["outer"][0]) - 14
            ay0 = min(pA["outer"][1], pB["outer"][1]) - 14
            ax1 = max(pA["outer"][0], pB["outer"][0]) + 14
            ay1 = max(pA["outer"][1], pB["outer"][1]) + 14
            area = Area(self.b, ax0, ay0, ax1, ay1)
            start = (pA["outer"][0], pA["outer"][1], pA["z"], pA["dir"])
            q3 = pB["rowA"][PLAT + 3]
            goal = (q3[0], q3[1], pB["z"], (pB["dir"] + 2) % 4)
            forbid = frozenset(pA["all"] + pB["all"])
            path = self.astar(start, goal, area, "track", max_nodes=self.args.max_nodes, forbid=forbid)
            if path:
                found = (pA, pB, path)
                break
        if not found:
            self.event("  no route found between platform candidates (%.0fs) - skipping pair" % (time.time() - t0))
            self.st["failed"][key] = self.day
            return False
        pA, pB, path = found
        sA = self.build_terminus(pA)
        if sA is None or (hubA is not None and sA != hubA):
            if sA is not None:
                self.remove_terminus(pA)
            self.event("  platform A failed / would not join hub - skipping")
            self.st["failed"][key] = self.day
            return False
        sB = self.build_terminus(pB)
        if sB is None or (hubB is not None and sB != hubB) or sB == sA:
            if sB is not None:
                self.remove_terminus(pB)
            self.remove_terminus(pA)
            self.event("  platform B failed / would not join hub - skipping")
            self.st["failed"][key] = self.day
            return False
        self.stations = {s["id"]: s for s in self.b.stations(owner=self.me)}
        for sid, hub in ((sA, hubA), (sB, hubB)):
            if hub is None:
                t2 = self.stations[sid]["town"]
                other = self.st["hubs"].get(str(t2))
                if other is not None and other != sid and other in self.stations:
                    self.event("  station landed in town %d which already has hub %d - rollback" % (t2, other))
                    self.remove_terminus(pA)
                    self.remove_terminus(pB)
                    self.st["failed"][key] = self.day
                    return False
        built, cost = self.build_path(path, "track")
        if not built:
            self.event("  route build failed - rolling back")
            self.remove_terminus(pB)
            self.remove_terminus(pA)
            self.st["failed"][key] = self.day
            return False
        self.event("  track built: %d pieces, cost %d, %.0fs search" % (len(built), cost, time.time() - t0))
        line = {"id": len(self.st["lines"]) + 1, "kind": "rail", "towns": [A["id"], B["id"]], "names": [A["name"], B["name"]],
                "stations": [sA, sB], "platforms": [pA, pB], "pieces": built, "vehicles": [], "builtDay": self.day, "layout": "dual"}
        self.st["hubs"].setdefault(str(A["id"]), sA)
        self.st["hubs"].setdefault(str(B["id"]), sB)
        self.st["lines"].append(line)
        self.save_state()
        self.event("  dual-platform termini with crossover + 2 two-way signals at each end")
        if self.add_train(line, spec, end=0):
            self.add_train(line, spec, end=1)
        return True

    def place_train(self, head, line, end=0):
        """Place a train on a free platform road of the line.
        The game always lays a newly placed train out from the clicked tile in the REVERSED direction, so clicking the
        outer platform tile leaves the tail past the exit signal. Clicking the exit-signal tile (index PLAT), facing the
        buffers, lays the whole train back into the platform, inside its signal block. Returns direction or None; the
        reasons for failures are kept in self.lastPlaceErrors."""
        self.lastPlaceErrors = []
        try:
            occ = set()
            for v in self.b.vehicles(owner=self.me):
                if v["id"] != head and v.get("placed"):
                    occ.add((v["trackX"] // 32, v["trackY"] // 32))
                    occ.update(tuple(t) for t in v.get("carTiles", []))
        except Exception:
            occ = set()
        for e in (end, 1 - end):
            plan = line["platforms"][e]
            d, z = plan["dir"], plan["z"]
            dual = plan.get("layout") == "dual"
            keys = ("rowA", "rowB") if dual else ("tiles",)
            for key in keys:
                row = [tuple(t) for t in plan.get(key, [])]
                if not row:
                    continue
                plat = [tuple(t) for t in plan.get("tiles" if key != "rowB" else "tilesB", row)]
                if any(t in occ for t in plat):
                    continue
                if dual and len(row) > PLAT:
                    tries = [(PLAT, d), (PLAT, d | 4)]
                    allowed = set(plat) | {row[PLAT]}
                else:
                    tries = [(i, dd) for i in (len(plat) - 1, len(plat) - 2, 0) for dd in (d | 4, d, ((d + 2) % 4) | 4, (d + 2) % 4)]
                    allowed = set(plat)
                for i, dd in tries:
                    x, y = row[i]
                    r = self.do("vehiclePlace", vehicle=head, tx=x, ty=y, baseZ=z, trackAndDirection=dd, trackProgress=0)
                    if not r.get("ok"):
                        self.lastPlaceErrors.append("end %d %s tile %d %s: %s" % (e, key, i, (x, y), (r.get("error") or "").strip()))
                        continue
                    v = next((q for q in self.b.vehicles(owner=self.me) if q["id"] == head), {})
                    cars = [tuple(t) for t in v.get("carTiles", [])]
                    if cars and all(c in allowed for c in cars):
                        return dd
                    if not dual:
                        return dd
                    self.lastPlaceErrors.append("end %d %s tile %d: train would stand outside the platform block %s" % (e, key, i, cars))
                    self.do("vehiclePickup", vehicle=head)
        return None

    def add_train(self, line, spec=None, end=0):
        head, cost, spec = self.buy_train_any()
        if head is None:
            return False
        dd = self.place_train(head, line, end)
        if dd is None:
            errs = self.lastPlaceErrors
            uniq = list(dict.fromkeys(e.split(": ", 1)[-1] for e in errs))
            self.event("  could not place train on line %d; selling. Reasons: %s" % (line["id"], "; ".join(uniq)[:400]))
            sr = self.do("vehicleSell", vehicle=head)
            if not sr.get("ok"):
                self.event("  selling the unplaced train %d failed: %s" % (head, sr.get("error")))
            line["placeFailDay"] = self.day
            return False
        self.add_orders(head, line["stations"])
        self.do("vehicleChangeRunningMode", vehicle=head, mode="start")
        line["vehicles"].append(head)
        line["model"] = spec["head"]
        self.event("  train %d (%s + %d cars) on line %d, cost %d" % (head, self.vobj[spec["head"]]["name"], len(spec["cars"]) - (1 if spec["kind"] == "mu" else 0), line["id"], cost))
        self.save_state()
        return True

    # ------------------------------------------------------------------ bus feeders (road A*)
    def build_feeder(self):
        """Bus feeder: an unconnected town C near a rail hub town H. Stops in C (C's hub) and in H joined to H's hub."""
        rail_towns = {t for l in self.st["lines"] for t in l["towns"]}
        net = {int(t): s for t, s in self.st["hubs"].items() if s in self.stations and int(t) in rail_towns}
        if not net:
            return False
        bus = self.best_bus()
        stopObj = self.busStops[0]["id"]
        if not bus:
            return False
        best = None
        for tid, hub in net.items():
            H = self.towns.get(tid)
            if not H:
                continue
            for C in self.towns.values():
                if str(C["id"]) in self.st["hubs"] or C["population"] < 120:
                    continue
                key = "bus-%d-%d" % (C["id"], tid)
                if key in self.st["failed"]:
                    continue
                dist = abs(C["tileX"] - H["tileX"]) + abs(C["tileY"] - H["tileY"])
                if dist < 8 or dist > 42:
                    continue
                sc = C["population"] / (dist + 5)
                if best is None or sc > best[0]:
                    best = (sc, C, H, hub, key)
        if not best:
            return False
        _, C, H, hub, key = best
        self.event("planning bus feeder %s -> hub %s" % (C["name"], H["name"]))
        if not self.borrow_for(120000):
            return False
        # stop in H joined to hub: town road tile within 2 tiles of hub tiles
        htiles = self.hub_tiles(hub)
        stopH = self.place_stop_near(H, stopObj, htiles, must_join=hub)
        if not stopH:
            self.event("  no road tile next to the %s hub - skipping" % H["name"])
            self.st["failed"][key] = self.day
            return False
        stopC = self.place_stop_near(C, stopObj, None, must_join=None)
        if not stopC:
            self.remove_stop(stopH)
            self.event("  no stop site in %s" % C["name"])
            self.st["failed"][key] = self.day
            return False
        self.stations = {s["id"]: s for s in self.b.stations(owner=self.me)}
        sC = stopC["station"]
        if self.stations.get(sC, {}).get("town") is not None:
            t2 = self.stations[sC]["town"]
            other = self.st["hubs"].get(str(t2))
            if other is not None and other != sC and other in self.stations:
                self.remove_stop(stopC)
                self.remove_stop(stopH)
                self.st["failed"][key] = self.day
                return False
        # connect roads: does a bus find its way? first try existing roads, else build road
        built = []
        if not self.roads_connected(stopC, stopH):
            built = self.connect_road(C, H)
            if built is None:
                self.remove_stop(stopC)
                self.remove_stop(stopH)
                self.event("  no road route - skipping")
                self.st["failed"][key] = self.day
                return False
        r = self.do("vehicleCreate", vehicleObjectId=bus["id"])
        if not r.get("ok"):
            return False
        head = r["last"]["vehicle"]
        placed = False
        for stp in (stopC, stopH):
            for dd in (stp["rotation"], (stp["rotation"] + 2) % 4):
                if self.do("vehiclePlace", vehicle=head, tx=stp["tx"], ty=stp["ty"], baseZ=stp["baseZ"], trackAndDirection=dd | (stp["roadId"] << 3)).get("ok"):
                    placed = True
                    break
            if placed:
                break
        if not placed:
            self.do("vehicleSell", vehicle=head)
            self.event("  could not place bus")
            return False
        self.add_orders(head, [sC, hub])
        self.do("vehicleChangeRunningMode", vehicle=head, mode="start")
        self.st["hubs"].setdefault(str(C["id"]), sC)
        f = {"id": len(self.st["feeders"]) + 1, "towns": [C["id"], H["id"]], "names": [C["name"], H["name"]], "stations": [sC, hub],
             "stops": [stopC, stopH], "roads": built, "vehicles": [head], "builtDay": self.day, "model": bus["id"]}
        self.st["feeders"].append(f)
        self.event("  bus %d (%s) %s <-> %s hub, new road pieces %d" % (head, bus["name"], C["name"], H["name"], len(built)))
        self.save_state()
        return True

    def place_stop_near(self, town, stopObj, near_tiles, must_join=None):
        cx, cy = town["tileX"], town["tileY"]
        if near_tiles:
            cand = sorted({(x + dx, y + dy) for x, y in near_tiles for dx in range(-2, 3) for dy in range(-2, 3)},
                          key=lambda t: abs(t[0] - cx) + abs(t[1] - cy))
        else:
            cand = sorted([(cx + dx, cy + dy) for dx in range(-4, 5) for dy in range(-4, 5)], key=lambda t: abs(t[0] - cx) + abs(t[1] - cy))
        A = Area(self.b, min(c[0] for c in cand), min(c[1] for c in cand), max(c[0] for c in cand), max(c[1] for c in cand))
        for x, y in cand:
            c = A.get(x, y)
            if not c or not (c[3] & F_ROAD) or (c[3] & F_STATION):
                continue
            rd = next((e for e in self.b.tile(x, y) if e["type"] == "road" and e["roadId"] == 0 and not e.get("hasStation")), None)
            if not rd:
                continue
            r = self.do("createRoadStation", tx=x, ty=y, baseZ=rd["baseZ"], rotation=rd["rotation"], roadId=0, index=0,
                        roadObjectId=rd["roadObjectId"], type=stopObj)
            if not r.get("ok"):
                continue
            st = r["last"]["station"]
            stp = {"tx": x, "ty": y, "baseZ": rd["baseZ"], "rotation": rd["rotation"], "roadId": 0, "roadObjectId": rd["roadObjectId"], "station": st}
            if must_join is not None and st != must_join:
                self.remove_stop(stp)
                continue
            if must_join is None and st in self.stations:
                # joined some existing station of ours: that town already has a hub - not a new town stop
                self.remove_stop(stp)
                continue
            return stp
        return None

    def remove_stop(self, stp):
        self.do("removeRoadStation", tx=stp["tx"], ty=stp["ty"], baseZ=stp["baseZ"], rotation=stp["rotation"], roadId=stp["roadId"],
                index=0, roadObjectId=stp["roadObjectId"])

    def road_graph_tiles(self, area):
        return {(x, y) for y in range(area.y0, area.y1 + 1) for x in range(area.x0, area.x1 + 1) if (area.get(x, y)[3] & F_ROAD)}

    def roads_connected(self, s1, s2):
        x0, y0 = min(s1["tx"], s2["tx"]) - 10, min(s1["ty"], s2["ty"]) - 10
        x1, y1 = max(s1["tx"], s2["tx"]) + 10, max(s1["ty"], s2["ty"]) + 10
        A = Area(self.b, x0, y0, x1, y1)
        roads = self.road_graph_tiles(A)
        seen, stack = {(s1["tx"], s1["ty"])}, [(s1["tx"], s1["ty"])]
        while stack:   # tile-adjacency flood fill (approximation of road connectivity)
            x, y = stack.pop()
            if (x, y) == (s2["tx"], s2["ty"]):
                return True
            for dx, dy in DIRS:
                n = (x + dx, y + dy)
                if n in roads and n not in seen:
                    seen.add(n)
                    stack.append(n)
        return False

    def connect_road(self, C, H):
        """Road A* from the edge of C's road network to the edge of H's road network."""
        x0, y0 = min(C["tileX"], H["tileX"]) - 12, min(C["tileY"], H["tileY"]) - 12
        x1, y1 = max(C["tileX"], H["tileX"]) + 12, max(C["tileY"], H["tileY"]) + 12
        A = Area(self.b, x0, y0, x1, y1)
        roads = self.road_graph_tiles(A)
        def comp(cx, cy):
            start = min(roads, key=lambda t: abs(t[0] - cx) + abs(t[1] - cy), default=None)
            if start is None:
                return set()
            seen, stack = {start}, [start]
            while stack:
                x, y = stack.pop()
                for dx, dy in DIRS:
                    n = (x + dx, y + dy)
                    if n in roads and n not in seen:
                        seen.add(n)
                        stack.append(n)
            return seen
        cC, cH = comp(C["tileX"], C["tileY"]), comp(H["tileX"], H["tileY"])
        if not cC or not cH:
            return None
        # road ends of C facing H: road tile with a free neighbour toward H
        def ends(comp_tiles, target):
            out = []
            for x, y in comp_tiles:
                c = A.get(x, y)
                if c[1] != 0:
                    continue
                for d, (dx, dy) in enumerate(DIRS):
                    n = (x + dx, y + dy)
                    nc = A.get(*n)
                    if nc and n not in roads and nc[2] == 0 and (nc[3] & ~F_TREE) == 0:
                        out.append((abs(n[0] - target[0]) + abs(n[1] - target[1]), (x, y), n, d, c[0]))
            return sorted(out)[:6]
        eC = ends(cC, (H["tileX"], H["tileY"]))
        eH = ends(cH, (C["tileX"], C["tileY"]))
        for _, rc, nC, dC, zC in eC[:3]:
            for _, rh, nH, dH, zH in eH[:3]:
                # build from free tile nC heading dC; goal: arrive at road tile rh heading opposite of dH
                start = (nC[0], nC[1], zC, dC)
                goal = (rh[0], rh[1], zH, (dH + 2) % 4)
                path = self.astar(start, goal, A, "road", max_nodes=2500, forbid=frozenset())
                if not path:
                    continue
                built, cost = self.build_path(path, "road")
                if built is None:
                    continue
                # junctions onto the town roads at both ends (same road type as the town road there)
                okj = True
                for (jx, jy), jz, jr in ((rc, zC, dC), (rh, zH, (dH + 2) % 4)):
                    if not self.road_junction(jx, jy, jz, jr):
                        okj = False
                        break
                if okj:
                    self.event("  road built %d pieces cost %d" % (len(built), cost))
                    return built
                self.unbuild_path(built, "road")
        return None

    def road_junction(self, x, y, z, r):
        """Make the town road on tile (x,y) open toward rotation r (junction). True if connected."""
        els = [e for e in self.b.tile(x, y) if e["type"] == "road"]
        if any(e["roadId"] == 0 and e["rotation"] % 2 == r % 2 for e in els):
            return True      # already a straight road along that axis
        objs = [e["roadObjectId"] for e in els] + [self.road]
        for obj in dict.fromkeys(objs):
            if self.do("createRoad", tx=x, ty=y, baseZ=z, rotation=r, roadId=0, roadObjectId=obj).get("ok"):
                return True
        return False

    # ------------------------------------------------------------------ air
    def build_air(self):
        if self.year < 1970:
            return False
        ap = [a for a in self.objs["airport"] if self.available(a) and len(a.get("terminalNodes", [])) >= 2]
        if not ap:
            return False
        ap = min(ap, key=lambda a: a.get("costFactor", 0))
        hubs = {int(t): s for t, s in self.st["hubs"].items() if s in self.stations}
        have = {a["towns"][i] for a in self.st["air"] for i in (0, 1)}
        cands = [self.towns[t] for t in hubs if t in self.towns and self.towns[t]["population"] >= self.args.air_pop]
        best = None
        for a in cands:
            for b in cands:
                if a["id"] >= b["id"]:
                    continue
                key = "air-%d-%d" % (a["id"], b["id"])
                if key in self.st["failed"] or a["id"] in have or b["id"] in have:
                    continue
                dist = abs(a["tileX"] - b["tileX"]) + abs(a["tileY"] - b["tileY"])
                if dist < 70:
                    continue
                sc = (a["population"] + b["population"]) * min(dist, 200)
                if best is None or sc > best[0]:
                    best = (sc, a, b, key)
        if not best:
            return False
        _, A, B, key = best
        plane = self.best_plane(0)
        if not plane:
            return False
        if not self.borrow_for(700000):
            return False
        self.event("planning air route %s <-> %s" % (A["name"], B["name"]))
        built = []
        for T in (A, B):
            hub = hubs[T["id"]]
            res = self.place_airport(T, ap, hub)
            if not res:
                for t in built:
                    self.do("removeAirport", tx=t[0], ty=t[1], baseZ=t[2])
                self.st["failed"][key] = self.day
                self.event("  no airport site joining the %s hub" % T["name"])
                return False
            built.append(res)
        r = self.do("vehicleCreate", vehicleObjectId=plane["id"])
        if not r.get("ok"):
            return False
        head = r["last"]["vehicle"]
        sid = hubs[A["id"]]
        ok = any(self.do("vehiclePlaceAir", vehicle=head, station=sid, airportNode=n).get("ok") for n in ap["terminalNodes"])
        if not ok:
            self.do("vehicleSell", vehicle=head)
            return False
        self.add_orders(head, [hubs[A["id"]], hubs[B["id"]]])
        self.do("vehicleChangeRunningMode", vehicle=head, mode="start")
        self.st["air"].append({"towns": [A["id"], B["id"]], "names": [A["name"], B["name"]], "stations": [hubs[A["id"]], hubs[B["id"]]],
                               "airports": built, "vehicles": [head], "model": plane["id"], "builtDay": self.day})
        self.event("  plane %d (%s) flying %s <-> %s" % (head, plane["name"], A["name"], B["name"]))
        self.save_state()
        return True

    def place_airport(self, town, ap, hub):
        htiles = self.hub_tiles(hub)
        hc = self.hub_center(hub)
        minX, maxX, minY, maxY = ap["minX"], ap["maxX"], ap["minY"], ap["maxY"]
        A = Area(self.b, hc[0] - 16, hc[1] - 16, hc[0] + 16, hc[1] + 16)
        cands = []
        for oy in range(hc[1] - 12, hc[1] + 13):
            for ox in range(hc[0] - 12, hc[0] + 13):
                foot = [(ox + dx, oy + dy) for dx in range(minX, maxX + 1) for dy in range(minY, maxY + 1)]
                if min(cheb(f, h) for f in foot[::1] for h in htiles) > 2:
                    continue
                cells = [A.get(*f) for f in foot]
                if any(c is None for c in cells):
                    continue
                z = cells[0][0]
                if not all(c[0] == z and c[1] == 0 and c[2] == 0 and (c[3] & ~F_TREE) == 0 for c in cells):
                    continue
                cands.append((cheb((ox, oy), hc), ox, oy, z))
        if not cands and self.args.terraform_airports:
            cands = self.airport_terraform_sites(A, htiles, hc, minX, maxX, minY, maxY)
        for _, ox, oy, z in sorted(cands)[:20]:
            r = self.do("createAirport", tx=ox, ty=oy, baseZ=z, rotation=0, type=ap["id"])
            if r.get("ok"):
                st = r["last"]["station"]
                if st == hub or st == NONE:
                    self.stations = {s["id"]: s for s in self.b.stations(owner=self.me)}
                    if any((p[0] // 32, p[1] // 32) == (ox, oy) for p in self.stations[hub]["tiles"]) or st == hub:
                        return [ox, oy, z]
                self.do("removeAirport", tx=ox, ty=oy, baseZ=z)
        return None

    def airport_terraform_sites(self, A, htiles, hc, minX, maxX, minY, maxY):
        """No flat site next to the hub: pick the clear footprint needing least earthworks and flatten it."""
        best = None
        for oy in range(hc[1] - 12, hc[1] + 13):
            for ox in range(hc[0] - 12, hc[0] + 13):
                foot = [(ox + dx, oy + dy) for dx in range(minX, maxX + 1) for dy in range(minY, maxY + 1)]
                if min(cheb(f, h) for f in foot for h in htiles) > 2:
                    continue
                cells = [A.get(*f) for f in foot]
                if any(c is None or c[2] or (c[3] & ~F_TREE) for c in cells):
                    continue
                hs = sorted(c[0] for c in cells)
                zt = hs[len(hs) // 2]
                vol = sum(abs(c[0] - zt) // 4 + (1 if c[1] else 0) for c in cells)
                if best is None or vol < best[0]:
                    best = (vol, ox, oy, zt, foot)
        if not best or best[0] > self.args.max_earthworks:
            return []
        vol, ox, oy, zt, foot = best
        self.event("  flattening airport site (%d,%d) to z%d, ~%d land steps" % (ox, oy, zt, vol))
        for x, y in foot:
            for _ in range(8):
                c = self.b.area(x, y, x, y)["rows"][0][0]
                if c[1] == 0 and c[0] == zt:
                    break
                if c[0] >= zt and (c[0] > zt or c[1]):
                    r = self.do("lowerLand", x=x * 32, y=y * 32, x0=x * 32, y0=y * 32, x1=x * 32, y1=y * 32)
                else:
                    r = self.do("raiseLand", x=x * 32, y=y * 32, x0=x * 32, y0=y * 32, x1=x * 32, y1=y * 32)
                if not r.get("ok"):
                    break
        return [(0, ox, oy, zt)]

    # ------------------------------------------------------------------ maintenance
    def all_routes(self):
        return self.st["lines"] + self.st["feeders"] + self.st["air"]

    def audit_duplicates(self):
        by_town = {}
        for s in self.stations.values():
            by_town.setdefault(s["town"], []).append(s["id"])
        dups = {t: v for t, v in by_town.items() if len(v) > 1}
        for t, sids in dups.items():
            hub = self.st["hubs"].get(str(t))
            for sid in sids:
                if sid != hub and not self.station_in_use(sid):
                    self.event("duplicate unused station %d in town %d - removing" % (sid, t))
                    self.remove_station_tiles(sid)
        return dups

    def station_in_use(self, sid):
        for v in self.vehicles.values():
            if any(o.get("station") == sid for o in v.get("orders", [])):
                return True
        return False

    def close_unused(self):
        un = self.st["unused"]
        protected = {s for r in self.all_routes() for s in r["stations"]}
        for sid in list(self.stations):
            if self.station_in_use(sid) or sid in protected:
                un.pop(str(sid), None)
                continue
            first = un.setdefault(str(sid), self.day)
            if self.day - first >= 90:
                self.event("closing unused station %d (%s)" % (sid, self.stations[sid]["name"]))
                self.remove_station_tiles(sid)
                un.pop(str(sid), None)
                for t, s in list(self.st["hubs"].items()):
                    if s == sid:
                        del self.st["hubs"][t]

    def verify_routes(self):
        """Every route vehicle must visit all stations of its route within 120 days, else the route is broken."""
        for route in list(self.st["feeders"]) + self.st["lines"] + self.st["air"]:
            vis = route.setdefault("visited", [])
            for vid in route["vehicles"]:
                v = self.vehicles.get(vid)
                if v and v["stationId"] != NONE and v["stationId"] not in vis:
                    vis.append(v["stationId"])
            if all(s in vis for s in route["stations"]):
                route["verified"] = True
                continue
            if self.day - route["builtDay"] > 120 and not route.get("verified"):
                if route in self.st["feeders"]:
                    self.event("feeder %s <-> %s never completed a round trip - dismantling" % tuple(route["names"]))
                    for vid in route["vehicles"]:
                        self.do("vehiclePickup", vehicle=vid)
                        self.do("vehicleSell", vehicle=vid)
                    for stp in route["stops"]:
                        self.remove_stop(stp)
                    self.st["failed"]["bus-%d-%d" % tuple(route["towns"])] = self.day
                    self.st["feeders"].remove(route)
                    hub_c = self.st["hubs"].get(str(route["towns"][0]))
                    if hub_c == route["stations"][0]:
                        del self.st["hubs"][str(route["towns"][0])]
                else:
                    route["builtDay"] = self.day     # rail/air: stall handler flips the train; re-check later
                    self.event("route %s <-> %s not yet verified - stall handling" % tuple(route["names"]))

    # vehicle statuses (OpenLoco VehicleHead Status)
    ST_STOPPED, ST_TRAVEL, ST_SIGNAL, ST_APPROACH, ST_UNLOAD, ST_LOAD, ST_BROKEN, ST_CRASHED, ST_STUCK = 1, 2, 3, 4, 5, 6, 7, 8, 9

    def platform_row_of(self, route, tile):
        for end, plan in enumerate(route.get("platforms", [])):
            for key in ("tiles", "tilesB"):
                row = [tuple(t) for t in plan.get(key, [])]
                if tile in row:
                    return end, plan, row
        return None, None, None

    def check_stalls(self):
        """Stalled-vehicle handling. A vehicle that is loading/unloading, approaching, waiting at a signal, broken down,
        crashed or in the air is NEVER touched. Only a train stuck on the two buffer-end tiles of one of its own platform
        roads (i.e. placed facing the buffer stop) is picked up and turned round on that same platform road, and only if
        no other train is on that road. Anywhere else (open line, bridges) we only re-send 'start'."""
        stall = self.st["stall"]
        for route in self.all_routes():
            for vid in list(route["vehicles"]):
                v = self.vehicles.get(vid)
                if not v:
                    route["vehicles"].remove(vid)
                    stall.pop(str(vid), None)
                    continue
                pos = [v["x"], v["y"]]
                rec = stall.get(str(vid))
                if rec is None or rec["pos"] != pos or rec.get("status") != v["status"]:
                    stall[str(vid)] = {"pos": pos, "day": self.day, "status": v["status"]}
                    continue
                days = self.day - rec["day"]
                if v["mode"] == 2 or days < 30:
                    continue
                if v["status"] in (self.ST_SIGNAL,):
                    if days >= 90 and not rec.get("warned"):
                        self.event("vehicle %d has waited at a signal for %d days (possible deadlock) - not touching it" % (vid, days))
                        rec["warned"] = True
                    continue
                if v["status"] not in (self.ST_STOPPED, self.ST_TRAVEL, self.ST_STUCK):
                    continue      # loading/unloading/approaching/broken/crashed: leave alone
                tile = (v["trackX"] // 32, v["trackY"] // 32)
                end, plan, row = self.platform_row_of(route, tile) if route.get("kind") == "rail" else (None, None, None)
                if end is not None and row.index(tile) <= 1:
                    others = [o for o in route["vehicles"] if o != vid and o in self.vehicles and
                              (self.vehicles[o]["trackX"] // 32, self.vehicles[o]["trackY"] // 32) in row]
                    if others:
                        continue
                    self.event("train %d stuck facing the buffer at platform (%d,%d) - turning it round on the same platform road" % (vid, tile[0], tile[1]))
                    if self.do("vehiclePickup", vehicle=vid).get("ok"):
                        placed = False
                        x, y = row[-1]
                        for dd in ((plan["dir"] + 2) % 4, plan["dir"], ((plan["dir"] + 2) % 4) | 4, plan["dir"] | 4):
                            if self.do("vehiclePlace", vehicle=vid, tx=x, ty=y, baseZ=plan["z"], trackAndDirection=dd).get("ok"):
                                placed = True
                                break
                        if not placed:
                            self.event("  could not re-place train %d; it stays picked up for the next audit" % vid)
                    self.do("vehicleChangeRunningMode", vehicle=vid, mode="start")
                else:
                    self.event("vehicle %d stationary %d days (status %d) away from a platform buffer - re-sending start only" % (vid, days, v["status"]))
                    self.do("vehicleChangeRunningMode", vehicle=vid, mode="start")
                stall[str(vid)] = {"pos": pos, "day": self.day, "status": v["status"]}

    def fix_unplaced(self):
        """Trains left unplaced (picked up) get put back on a free platform road of their line."""
        for line in self.st["lines"]:
            for vid in line["vehicles"]:
                v = self.vehicles.get(vid)
                if v and not v.get("placed", True):
                    for end in (0, 1):
                        if self.place_train(vid, line, end) is not None:
                            self.do("vehicleChangeRunningMode", vehicle=vid, mode="start")
                            self.event("re-placed train %d at end %d" % (vid, end))
                            break

    def fix_missing_cars(self):
        """Locomotives that lost their passenger cars (e.g. after a failed renewal) get cars attached again while stopped."""
        car = None
        for line in self.st["lines"]:
            for vid in line["vehicles"]:
                v = self.vehicles.get(vid)
                if not v or v["status"] == self.ST_CRASHED or not v["cars"]:
                    continue
                head_obj = self.vobj.get(v["cars"][0])
                if not head_obj or head_obj["power"] == 0 or self.carries_pax(head_obj):
                    continue
                if any(self.carries_pax(self.vobj[c]) for c in v["cars"][1:] if c in self.vobj):
                    continue
                if car is None:
                    cands = [c for c in self.train_candidates() if c["kind"] == "loco"]
                    car = cands[0]["cars"][0] if cands else False
                if car is False:
                    continue
                if v["status"] not in (self.ST_STOPPED, self.ST_LOAD, self.ST_UNLOAD, self.ST_SIGNAL) or v["stationId"] == NONE:
                    continue
                price = self.obj_cost(car) or 100000
                if not self.borrow_for(2 * price + 10000):
                    return
                added = 0
                for _ in range(2):
                    rr = self.do("vehicleCreate", vehicleObjectId=car, attachTo=vid)
                    if rr.get("ok"):
                        added += 1
                    else:
                        self.event("  could not attach car to train %d: %s" % (vid, rr.get("error")))
                        break
                if added:
                    self.event("train %d had no passenger cars - attached %d %s" % (vid, added, self.vobj[car]["name"]))
                    self.refresh()

    def clear_crashed(self):
        """Remove crashed trains of our company with the bridge command clearCrashedVehicle (only crashed heads are
        accepted by the bridge). Wrecks otherwise stay forever and block the line's signal blocks."""
        for vid, v in list(self.vehicles.items()):
            if v["status"] != self.ST_CRASHED:
                continue
            r = self.b.do("clearCrashedVehicle", vehicle=vid)
            if r.get("ok") and r.get("removed", True):
                self.event("removed crashed vehicle %d (clearCrashedVehicle)" % vid)
            else:
                self.event("could not remove crashed vehicle %d: %s" % (vid, r.get("error")))
            for route in self.all_routes():
                if vid in route["vehicles"]:
                    route["vehicles"].remove(vid)
            if vid in self.st.get("wrecks", []):
                self.st["wrecks"].remove(vid)

    def maintain_lines(self):
        room = self.co["cash"] + self.co["maxLoan"] - self.co["loan"]
        for line in list(self.st["lines"]):
            line["vehicles"] = [v for v in line["vehicles"] if v in self.vehicles]
            wrecked = [v for v in line["vehicles"] if self.vehicles[v]["status"] == self.ST_CRASHED]
            for v in wrecked:
                self.event("train %d on line %d is a crash wreck - no longer counted; a replacement will be bought" % (v, line["id"]))
                line["vehicles"].remove(v)
                self.st.setdefault("wrecks", []).append(v)
            if not all(s in self.stations for s in line["stations"]):
                # stations lost: dismantle the dead line so the pair can be rebuilt with the dual layout
                self.event("line %d (%s <-> %s) lost its stations - dismantling it for a rebuild" % (line["id"], line["names"][0], line["names"][1]))
                for vid in line["vehicles"]:
                    self.do("vehiclePickup", vehicle=vid)
                    self.do("vehicleSell", vehicle=vid)
                self.unbuild_path(line["pieces"], "track")
                for plan in line["platforms"]:
                    self.remove_any_terminus(plan)
                for t, sid in list(zip(line["towns"], line["stations"])):
                    if self.st["hubs"].get(str(t)) == sid and sid not in self.stations:
                        del self.st["hubs"][str(t)]
                self.st["failed"].pop("%d-%d" % tuple(sorted(line["towns"])), None)
                self.st["lines"].remove(line)
                self.st.setdefault("rebuild", []).append(sorted(line["towns"]))
                self.refresh()
                continue
            if line.get("layout") != "dual" and not line.get("upgradeNote") and room > 60000:
                why = self.upgrade_line(line)
                if why:
                    line["upgradeNote"] = why
                    self.event("line %d stays single-platform/1 train: %s" % (line["id"], why))
                else:
                    self.event("line %d upgraded to dual-platform termini with crossovers + signals" % line["id"])
                self.refresh()
                room = self.co["cash"] + self.co["maxLoan"] - self.co["loan"]
            want = 2 if line.get("layout") == "dual" else 1
            if len(line["vehicles"]) < want:
                spec = self.best_train()
                cands = self.train_candidates()
                need = min([self.consist_cost(c) for c in cands] or [10 ** 9]) + 20000
                if spec and room > need and self.day - line.get("placeFailDay", -10 ** 6) >= 30:
                    self.event("line %d (%s <-> %s) has %d/%d trains - buying one" % (line["id"], line["names"][0], line["names"][1], len(line["vehicles"]), want))
                    used = {self.platform_row_of(line, (self.vehicles[v]["trackX"] // 32, self.vehicles[v]["trackY"] // 32))[0] for v in line["vehicles"] if v in self.vehicles}
                    end = 1 if 0 in used else 0
                    self.add_train(line, spec, end=end)
                    self.refresh()
                    room = self.co["cash"] + self.co["maxLoan"] - self.co["loan"]
        # orphan vehicles (no route) are sold
        owned = {v for r in self.all_routes() for v in r["vehicles"]} | set(self.st.get("wrecks", []))
        for vid, v in self.vehicles.items():
            if vid not in owned:
                if v["status"] == self.ST_CRASHED:
                    continue          # wreck: the game clears it by itself; it cannot be sold
                self.event("selling orphan vehicle %d" % vid)
                self.do("vehiclePickup", vehicle=vid)
                self.do("vehicleSell", vehicle=vid)

    def renew(self):
        spec = self.best_train()
        for line in self.st["lines"]:
            for vid in list(line["vehicles"]):
                v = self.vehicles.get(vid)
                if not v:
                    continue
                if v["status"] == self.ST_CRASHED:
                    continue
                head = v["cars"][0] if v["cars"] else None
                cur = self.vobj.get(head)
                old = v["ageDays"] > 365 * 20 or (v["reliability"] < 35 and v["ageDays"] > 365 * 4)
                better = spec and cur and spec["head"] != head and spec["speed"] >= cur["speed"] * 1.15
                if not (old or better):
                    continue
                if v["stationId"] == NONE:
                    continue   # replace only while standing at a station
                cands = self.train_candidates()
                if not cands or not self.borrow_for(min(self.consist_cost(c) for c in cands) + 20000):
                    return      # can't afford a replacement: keep the old train running
                why = "old/unreliable" if old else "faster model %s" % self.vobj[spec["head"]]["name"]
                self.do("vehiclePickup", vehicle=vid)
                sold = self.do("vehicleSell", vehicle=vid).get("ok")
                if not sold:
                    # keep the old train: put it back on its platform and leave it on the line
                    for end in (0, 1):
                        if self.place_train(vid, line, end) is not None:
                            break
                    self.do("vehicleChangeRunningMode", vehicle=vid, mode="start")
                    self.event("renewing train %d on line %d (%s): old train could not be sold - keeping it" % (vid, line["id"], why))
                    continue
                line["vehicles"].remove(vid)
                self.event("renewing train %d on line %d (%s), sold=%s" % (vid, line["id"], why, sold))
                self.add_train(line, spec)
        bus = self.best_bus()
        for f in self.st["feeders"]:
            for vid in list(f["vehicles"]):
                v = self.vehicles.get(vid)
                if not v or v["stationId"] == NONE:
                    continue
                cur = self.vobj.get(v["cars"][0] if v["cars"] else None)
                old = v["ageDays"] > 365 * 15 or (v["reliability"] < 35 and v["ageDays"] > 365 * 4)
                better = bus and cur and bus["id"] != cur["id"] and bus["speed"] >= cur["speed"] * 1.15
                if not (old or better):
                    continue
                r = self.do("vehicleCreate", vehicleObjectId=bus["id"])
                if not r.get("ok"):
                    continue
                nh = r["last"]["vehicle"]
                stp = f["stops"][0]
                if not any(self.do("vehiclePlace", vehicle=nh, tx=stp["tx"], ty=stp["ty"], baseZ=stp["baseZ"], trackAndDirection=dd | (stp["roadId"] << 3)).get("ok")
                           for dd in (stp["rotation"], (stp["rotation"] + 2) % 4)):
                    self.do("vehicleSell", vehicle=nh)
                    continue
                self.add_orders(nh, f["stations"])
                self.do("vehicleChangeRunningMode", vehicle=nh, mode="start")
                self.do("vehiclePickup", vehicle=vid)
                self.do("vehicleSell", vehicle=vid)
                f["vehicles"] = [x for x in f["vehicles"] if x != vid] + [nh]
                self.event("renewed bus %d -> %d on feeder %d" % (vid, nh, f["id"]))

    def upgrade_bridges(self):
        order = self.bridge_order()
        if not order:
            return
        for line in self.st["lines"]:
            spd = max([self.vobj[self.vehicles[v]["cars"][0]]["speed"] for v in line["vehicles"] if v in self.vehicles and self.vehicles[v]["cars"]] or [0])
            busy = any(self.vehicles[v]["stationId"] == NONE for v in line["vehicles"] if v in self.vehicles)
            if busy:
                continue    # only touch the line while its train stands in a station
            for p in line["pieces"]:
                pid, x, y, z, d, bid = p
                if bid is None or self.bridge_speed(bid) >= max(spd, 1):
                    continue
                for nb in order:
                    if self.bridge_speed(nb) <= self.bridge_speed(bid):
                        break
                    if not self.do("createTrack", dry=False, tx=x, ty=y, baseZ=z, rotation=d, trackId=pid, trackObjectId=self.trk, bridge=nb, **{}).get("ok"):
                        self.do("removeTrack", tx=x, ty=y, baseZ=z, rotation=d, trackId=pid, index=0, trackObjectId=self.trk)
                        if self.do("createTrack", tx=x, ty=y, baseZ=z, rotation=d, trackId=pid, trackObjectId=self.trk, bridge=nb).get("ok"):
                            self.event("bridge at (%d,%d) upgraded %s -> %s" % (x, y, self.bridges[bid]["name"], self.bridges[nb]["name"]))
                            p[5] = nb
                            break
                        self.do("createTrack", tx=x, ty=y, baseZ=z, rotation=d, trackId=pid, trackObjectId=self.trk, bridge=bid)

    # ------------------------------------------------------------------ main loop
    def manage(self):
        self.refresh()
        self.check_stalls()
        self.fix_unplaced()
        self.verify_routes()
        self.clear_crashed()
        self.refresh()
        self.maintain_lines()
        self.refresh()
        self.fix_missing_cars()
        dups = self.audit_duplicates()
        if self.day - self.st.get("lastRenewDay", 0) >= 90:
            self.renew()
            self.upgrade_bridges()
            self.close_unused()
            self.st["lastRenewDay"] = self.day
        if self.day - self.st["lastExpandDay"] >= self.args.expand_days:
            self.co = next(c for c in self.b.companies() if c["id"] == self.me)
            funds = self.co["cash"] + self.co["maxLoan"] - self.co["loan"]
            did = False
            prof = sum(v["profitRecent4Months"] for v in self.vehicles.values())
            healthy = len(self.st["lines"]) < 2 or prof > 0 or self.co["cash"] > 300000
            if funds > 450000 and healthy and len(self.st["lines"]) < self.args.max_lines:
                for _ in range(3):
                    if self.build_rail_line():
                        did = True
                        break
            self.refresh()
            funds = self.co["cash"] + self.co["maxLoan"] - self.co["loan"]
            if funds > 200000 and self.st["lines"] and len(self.st["feeders"]) < self.args.max_feeders:
                did = self.build_feeder() or did
            self.refresh()
            funds = self.co["cash"] + self.co["maxLoan"] - self.co["loan"]
            if funds > 900000:
                did = self.build_air() or did
            self.st["lastExpandDay"] = self.day
        self.refresh()
        if self.co["cash"] < 25000 and self.co["loan"] < self.co["maxLoan"]:
            self.borrow_for(40000)      # never sit in negative cash (bankruptcy risk)
            self.refresh()
        self.repay()
        self.status_line(dups)
        self.save_state()

    def status_line(self, dups=None):
        c = self.co
        nveh = len(self.vehicles)
        prof = sum(v["profitRecent4Months"] for v in self.vehicles.values())
        log.info("[%s] cash %d loan %d | lines %d feeders %d air %d | stations %d vehicles %d | 4-month profit %d | dup towns %s",
                 self.datestr(), c["cash"], c["loan"], len(self.st["lines"]), len(self.st["feeders"]), len(self.st["air"]),
                 len(self.stations), nveh, prof, dups or {})
        status = {"date": self.datestr(), "dayCount": self.day, "cash": c["cash"], "loan": c["loan"], "maxLoan": c["maxLoan"],
                  "lines": [(l["names"], l["stations"], l["vehicles"]) for l in self.st["lines"]],
                  "feeders": [(f["names"], f["stations"], f["vehicles"]) for f in self.st["feeders"]],
                  "air": [(a["names"], a["stations"], a["vehicles"]) for a in self.st["air"]],
                  "stations": {s["id"]: [s["name"], self.towns.get(s["town"], {}).get("name"), s["numTiles"], {x["cargo"]: x["quantity"] for x in s["cargo"] if x["quantity"] or x["accepted"]}] for s in self.stations.values()},
                  "vehicles": {v["id"]: [self.vobj.get(v["cars"][0], {}).get("name") if v["cars"] else None, v["profitThisMonth"], v["profitRecent4Months"],
                                         v["status"], v["stationId"]] for v in self.vehicles.values()},
                  "duplicateTowns": dups or {}, "updated": time.strftime("%Y-%m-%d %H:%M:%S %Z")}
        os.makedirs(os.path.dirname(os.path.abspath(self.status_path)), exist_ok=True)
        with open(self.status_path, "w") as f:
            json.dump(status, f, indent=1)

    def autosave(self, force=False):
        if not self.live_save:
            return
        if force or self.day - self.st["lastSaveDay"] >= self.args.save_days:
            os.makedirs(os.path.dirname(os.path.abspath(self.live_save)), exist_ok=True)
            r = self.b.save(self.live_save)
            self.st["lastSaveDay"] = self.day
            log.info("autosaved %s (%s)", self.live_save, r.get("ok"))

    def boot(self):
        info = self.b.info()
        path = info.get("savePath") or ""
        if self.live_save:
            if self.args.fresh or not os.path.exists(self.live_save):
                if not self.clean_save or not os.path.exists(self.clean_save):
                    raise BridgeError("live save does not exist and --clean-save was not provided")
                os.makedirs(os.path.dirname(os.path.abspath(self.live_save)), exist_ok=True)
                shutil.copyfile(self.clean_save, self.live_save)
                self.st = {"hubs": {}, "lines": [], "feeders": [], "air": [], "failed": {}, "unused": {},
                           "lastSaveDay": 0, "lastManageDay": 0, "lastExpandDay": 0, "stall": {}, "events": []}
                self.save_state()
                self.b.load(self.live_save)
            elif os.path.realpath(path) != os.path.realpath(self.live_save) or info["scene"] != "play":
                self.b.load(self.live_save)
        time.sleep(2)
        self.b.wait_scene("play", timeout=120)
        self.b.call("closeWindows")
        self.load_objects()
        self.refresh()
        self.b.pause(False)
        self.b.set_speed(self.args.speed)
        log.info("playing %s on day %d as company %d; speed %d", self.live_save or "(active game)", self.day, self.me, self.args.speed)

    def run(self):
        self.boot()
        signal.signal(signal.SIGTERM, lambda *a: setattr(self, "stop", True))
        signal.signal(signal.SIGINT, lambda *a: setattr(self, "stop", True))
        while not self.stop:
            try:
                info = self.b.info()
                self.info = info
                self.day = info["dayCount"]
                if info["scene"] != "play":
                    if not self.live_save:
                        log.warning("scene is %s and no --save configured - waiting", info["scene"])
                        time.sleep(self.args.interval)
                        continue
                    log.warning("scene is %s - reloading live save", info["scene"])
                    self.b.load(self.live_save)
                    self.b.wait_scene("play", timeout=120)
                    self.b.pause(False)
                    self.b.set_speed(self.args.speed)
                if info.get("paused") and not self.args.respect_pause:
                    self.b.pause(False)
                if self.day - self.st["lastManageDay"] >= self.args.manage_days:
                    self.st["lastManageDay"] = self.day
                    self.manage()
                self.autosave()
                if self.args.until_year and info["date"]["year"] >= self.args.until_year:
                    log.info("reached %d - stopping", self.args.until_year)
                    break
            except (BridgeError, OSError, ConnectionError) as e:
                log.warning("bridge problem: %s - reconnecting in 10s", e)
                time.sleep(10)
                try:
                    self.b = Bridge(path=self.args.socket, timeout=300)
                except Exception:
                    pass
                continue
            except Exception:
                log.exception("unexpected error in loop")
                time.sleep(5)
            time.sleep(self.args.interval)
        try:
            self.refresh()
            self.autosave(force=True)
            if self.args.pause_on_exit:
                self.b.pause(True)
            self.save_state()
        except Exception as e:
            log.warning("exit save failed: %s", e)
        log.info("rules player stopped")


def main():
    ap = argparse.ArgumentParser(description="Autonomous rules-based player for OpenLoco ScriptBridge")
    ap.add_argument("--socket", default=os.environ.get("OPENLOCO_BRIDGE_SOCKET", "/tmp/openloco-bridge.sock"),
                    help="path to OpenLoco ScriptBridge Unix domain socket")
    ap.add_argument("--data-dir", default=DEFAULT_DATA_DIR,
                    help="directory for state, status, and log files")
    ap.add_argument("--save", default=None,
                    help="path to live .SV5 save file for loading and autosaving (omit to play the active game)")
    ap.add_argument("--clean-save", default=None,
                    help="path to a clean starting .SV5 save (copied to --save on --fresh or if --save is missing)")
    ap.add_argument("--state", default=None, help="path to JSON state file (default: <data-dir>/rules_state.json)")
    ap.add_argument("--status", default=None, help="path to JSON status snapshot (default: <data-dir>/status.json)")
    ap.add_argument("--log", default=None, help="path to log file, or '-' for stderr (default: <data-dir>/rules_player.log)")
    ap.add_argument("--fresh", action="store_true", help="restart from --clean-save (overwrites --save and state)")
    ap.add_argument("--speed", type=int, default=2, help="game speed 0 normal, 1 fast, 2 faster")
    ap.add_argument("--interval", type=float, default=3.0)
    ap.add_argument("--manage-days", type=int, default=7)
    ap.add_argument("--expand-days", type=int, default=30)
    ap.add_argument("--save-days", type=int, default=30)
    ap.add_argument("--max-lines", type=int, default=40)
    ap.add_argument("--max-feeders", type=int, default=30)
    ap.add_argument("--max-nodes", type=int, default=5000)
    ap.add_argument("--air-pop", type=int, default=1000)
    ap.add_argument("--terraform-airports", type=int, default=1)
    ap.add_argument("--max-earthworks", type=int, default=60)
    ap.add_argument("--until-year", type=int, default=0)
    ap.add_argument("--respect-pause", action="store_true")
    ap.add_argument("--pause-on-exit", action="store_true", default=True)
    args = ap.parse_args()
    if args.state is None:
        args.state = os.path.join(args.data_dir, "rules_state.json")
    if args.status is None:
        args.status = os.path.join(args.data_dir, "status.json")
    if args.log is None:
        args.log = os.path.join(args.data_dir, "rules_player.log")
    if args.log == "-":
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    else:
        os.makedirs(os.path.dirname(os.path.abspath(args.log)), exist_ok=True)
        logging.basicConfig(filename=args.log, level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    Player(args).run()


if __name__ == "__main__":
    main()
