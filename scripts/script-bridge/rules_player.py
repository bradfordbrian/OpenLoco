[... earlier output omitted: 845 lines, 42058 characters dropped from the start ...]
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
