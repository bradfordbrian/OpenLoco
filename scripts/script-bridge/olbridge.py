#!/usr/bin/env python3
"""olbridge: Python client for OpenLoco's ScriptBridge.

OpenLoco listens on a Unix domain socket when OPENLOCO_BRIDGE_SOCKET is set (mode 0600).
Protocol: one JSON object per line in, one JSON object per line out. Every request has "op".

    from olbridge import Bridge
    b = Bridge()
    b.info()                       # scene, date, controlling company, ...
    b.towns(); b.stations(owner=b.me()); b.objects("vehicle")
    b.do("createTrack", tx=100, ty=100, baseZ=8, rotation=0, trackId=0, trackObjectId=0)

Ops (see ScriptBridge.cpp): ping, info, companies, towns, industries, stations[owner], vehicles[owner],
objects{type}, tile{tx,ty}, area{x0,y0,x1,y1}, do{cmd,args...,dry}, raw{id,eax..ebp,dry}, renameCompany{name},
setSpeed{speed 0..2}, pause{paused}, save{path}, load{path}, startScenario{path}, editorInit, editorOptions{...},
editorNext, editorGenerate, editorSaveScenario{path}, closeWindows.

Coordinates: world units, 32 per tile (kTileSize). z is world height = baseZ*4 (kSmallZStep).
Positions in "do" accept tx/ty (tiles) or x/y (world) and baseZ (small z) or z (world).
"""
import json, os, socket, time

DEFAULT_SOCKET = os.environ.get("OPENLOCO_BRIDGE_SOCKET", "/tmp/openloco-bridge.sock")
TILE = 32
SMALLZ = 4


class BridgeError(RuntimeError):
    pass


class Bridge:
    def __init__(self, path=DEFAULT_SOCKET, timeout=60.0):
        self.path = path
        self.timeout = timeout
        self._seq = 0
        self._connect()

    def _connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)
        self._buf = b""

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass

    def call(self, op, check=False, **kw):
        self._seq += 1
        req = {"op": op, "seq": self._seq}
        req.update(kw)
        self.sock.sendall((json.dumps(req) + "\n").encode())
        while b"\n" not in self._buf:
            chunk = self.sock.recv(1 << 20)
            if not chunk:
                raise BridgeError("bridge closed the connection")
            self._buf += chunk
        line, self._buf = self._buf.split(b"\n", 1)
        resp = json.loads(line.decode("utf-8", "replace"))
        if check and not resp.get("ok"):
            raise BridgeError(f"{op} failed: {resp.get('error')}")
        return resp

    # ---- state
    def ping(self): return self.call("ping")
    def info(self): return self.call("info", check=True)
    def me(self): return self.info()["controllingCompany"]
    def companies(self): return self.call("companies", check=True)["companies"]
    def company(self):
        me = self.me()
        return next(c for c in self.companies() if c["id"] == me)
    def towns(self): return self.call("towns", check=True)["towns"]
    def industries(self): return self.call("industries", check=True)["industries"]
    def stations(self, owner=None):
        kw = {} if owner is None else {"owner": owner}
        return self.call("stations", check=True, **kw)["stations"]
    def vehicles(self, owner=None):
        kw = {} if owner is None else {"owner": owner}
        return self.call("vehicles", check=True, **kw)["vehicles"]
    def objects(self, type_): return self.call("objects", check=True, type=type_)["objects"]
    def tile(self, tx, ty): return self.call("tile", check=True, tx=tx, ty=ty)["elements"]
    def area(self, x0, y0, x1, y1): return self.call("area", check=True, x0=x0, y0=y0, x1=x1, y1=y1)
    def surface(self, tx, ty):
        return next(e for e in self.tile(tx, ty) if e["type"] == "surface")

    # ---- commands
    def do(self, cmd, dry=False, check=False, **args):
        return self.call("do", check=check, cmd=cmd, dry=dry, args=args)
    def raw(self, id_, dry=False, **regs): return self.call("raw", id=id_, dry=dry, **regs)
    def rename_company(self, name): return self.call("renameCompany", check=True, name=name)
    def set_speed(self, speed): return self.call("setSpeed", check=True, speed=speed)
    def pause(self, paused=True): return self.call("pause", check=True, paused=paused)
    def save(self, path): return self.call("save", check=True, path=path)
    def load(self, path): return self.call("load", check=True, path=path)

    def wait_scene(self, scene, timeout=60):
        end = time.time() + timeout
        while time.time() < end:
            if self.info()["scene"] == scene:
                return True
            time.sleep(0.25)
        raise BridgeError(f"timed out waiting for scene {scene}")

    def wait_days(self, days, timeout=600):
        start = self.info()["dayCount"]
        end = time.time() + timeout
        while time.time() < end:
            if self.info()["dayCount"] - start >= days:
                return
            time.sleep(0.5)
        raise BridgeError("timed out waiting for game days")


if __name__ == "__main__":
    import sys
    b = Bridge()
    op = sys.argv[1] if len(sys.argv) > 1 else "info"
    kw = json.loads(sys.argv[2]) if len(sys.argv) > 2 else {}
    print(json.dumps(b.call(op, **kw), indent=1))
