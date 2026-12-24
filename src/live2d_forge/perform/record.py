# /// script
# requires-python = ">=3.10"
# dependencies = ["websockets>=13", "sounddevice>=0.4.6"]
# ///
"""VTube Studio recorder: parameters + events + microphone, no length limit.

Run it through `forge record`; it stays a self-contained script because from WSL2 it must run under Windows
Python (VTube Studio's localhost port is unreachable from WSL2). The result is one JSON object on stdout, progress
goes to stderr. Enter, Ctrl+C or --stop from another terminal stops it.

Session folder: meta.json, frames.jsonl (only changed values per sample), events.jsonl, audio.wav, clock.jsonl
All times are UNIX seconds; VTS and this script run on the same PC, so they share one clock.
"""
import argparse, asyncio, json, os, queue, sys, threading, time, wave
from pathlib import Path

PLUGIN = {"pluginName": "Live2D Forge Recorder", "pluginDeveloper": "live2d-forge"}
EVENTS = {"HotkeyTriggeredEvent": {}, "TrackingStatusChangedEvent": {}, "ModelLoadedEvent": {}, "ModelMovedEvent": {},
          "ModelAnimationEvent": {"ignoreLive2DItems": True, "ignoreIdleAnimations": True},
          "ExpressionToggledEvent": {"sendAllActiveStatesOnSubscription": False, "ignoreLive2DItems": True}}


class ApiError(Exception):
    pass


class Failure(SystemExit):
    """Ends the program with an error object, as every forge command does."""
    def __init__(self, code, message, fix=None):
        print(json.dumps({"error": {"code": code, "message": message, **({"fix": fix} if fix else {})}}, ensure_ascii=False), flush=True)
        super().__init__(1)


def say(text, end="\n"):
    print(text, end=end, file=sys.stderr, flush=True)


class Vts:
    """One websocket session; responses are matched by requestID, everything else is an event."""
    def __init__(self, ws, on_event):
        self.ws, self.on_event, self.n, self.waiting = ws, on_event, 0, {}
        self.reader = asyncio.create_task(self._read())

    async def _read(self):
        try:
            async for text in self.ws:
                m = json.loads(text)
                f = self.waiting.pop(m.get("requestID"), None)
                if f is None:
                    if m["messageType"].endswith("Event"):
                        self.on_event(m)
                elif not f.done():
                    if m["messageType"] == "APIError":
                        f.set_exception(ApiError(f"{m['data'].get('errorID')}: {m['data'].get('message')}"))
                    else:
                        f.set_result(m)
        finally:
            for f in self.waiting.values():
                if not f.done():
                    f.set_exception(ConnectionError("VTube Studio connection closed"))

    async def call(self, kind, data=None, timeout=5):
        self.n += 1
        rid = f"r{self.n}"
        f = self.waiting[rid] = asyncio.get_running_loop().create_future()
        try:
            await self.ws.send(json.dumps({"apiName": "VTubeStudioPublicAPI", "apiVersion": "1.0", "requestID": rid,
                                           "messageType": kind, "data": data or {}}))
            return await asyncio.wait_for(f, timeout)
        finally:
            self.waiting.pop(rid, None)


def token_path():
    return Path(os.environ.get("VTS_REC_TOKEN") or Path(os.environ.get("LOCALAPPDATA", Path.home() / ".config")) / "live2d-forge" / "vts-token")


async def connect(url, on_event):
    import websockets
    ws = await websockets.connect(url, max_size=None, open_timeout=5, compression=None)
    v = Vts(ws, on_event)
    p = token_path()
    for fresh in (False, True):
        if fresh or not p.is_file():
            say("Click Allow in the VTube Studio window…")
            token = (await v.call("AuthenticationTokenRequest", PLUGIN, 120))["data"]["authenticationToken"]
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(token)
        r = await v.call("AuthenticationRequest", {**PLUGIN, "authenticationToken": p.read_text().strip()})
        if r["data"]["authenticated"]:
            return v
    raise ApiError(r["data"]["reason"])


class Audio:
    """The callback only queues blocks; a thread writes them and logs (samples written, wall time) for sync."""
    def __init__(self, folder, rate, channels):
        self.wav = wave.open(str(folder / "audio.wav"), "wb")
        self.wav.setnchannels(channels); self.wav.setsampwidth(2); self.wav.setframerate(rate)
        self.clock = open(folder / "clock.jsonl", "w", encoding="utf8")
        self.q, self.samples, self.last, self.overflows = queue.Queue(), 0, 0.0, 0
        self.thread = threading.Thread(target=self._write); self.thread.start()

    def callback(self, data, frames, t, status):
        # Wall time at which the first sample of this block hit the converter.
        age = t.currentTime - t.inputBufferAdcTime
        self.q.put((bytes(data), frames, time.time() - (age if 0 <= age < 1 else 0), bool(status)))

    def _write(self):
        while (item := self.q.get()) is not None:
            data, frames, wall, bad = item
            if bad or wall - self.last >= 1:
                self.last = wall
                self.overflows += bad
                self.clock.write(json.dumps({"sample": self.samples, "t": round(wall, 4), "overflow": bad}) + "\n"); self.clock.flush()
            self.wav.writeframes(data)
            self.samples += frames

    def close(self):
        self.q.put(None); self.thread.join(); self.wav.close(); self.clock.close()


class Session:
    def __init__(self, folder):
        self.folder = folder
        self.frames = open(folder / "frames.jsonl", "w", encoding="utf8")
        self.events = open(folder / "events.jsonl", "w", encoding="utf8")
        self.last = {"out": {}, "in": {}}
        self.stamp = {"out": 0, "in": 0}
        self.count = {"out": 0, "in": 0}
        self.gap = self.expr = None
        self.ranges = {"out": {}, "in": {}}

    def event(self, kind, data, t=None):
        self.events.write(json.dumps({"t": t or time.time(), "type": kind, **data}, ensure_ascii=False) + "\n"); self.events.flush()

    def on_event(self, m):
        self.event(m["messageType"], m["data"], m["timestamp"] / 1000)

    def sample(self, key, m):
        d = m["data"]
        if m["timestamp"] <= self.stamp[key] or not d.get("modelLoaded", True):
            return
        params = d["parameters"] if key == "out" else d["defaultParameters"] + d["customParameters"]
        now = {p["name"]: round(p["value"], 5) for p in params}
        if self.stamp[key]:
            self.gap = max(self.gap or 0, (m["timestamp"] - self.stamp[key]) / 1000) if key == "out" else self.gap
        else:
            self.ranges[key] = {p["name"]: [p["min"], p["max"], p["defaultValue"]] for p in params}
        self.stamp[key] = m["timestamp"]
        self.count[key] += 1
        changed = {k: x for k, x in now.items() if self.last[key].get(k) != x}
        self.last[key] = now
        self.frames.write(json.dumps({"t": m["timestamp"] / 1000, key: changed}, separators=(",", ":")) + "\n")

    def close(self):
        self.frames.close(); self.events.close()


async def poll(v, s, key, kind, fps, stop):
    """Fixed-rate requests, at most 3 in flight, so a slow VTS lowers the rate instead of building a backlog."""
    busy, loop, failed = set(), asyncio.get_running_loop(), []

    async def one():
        try:
            s.sample(key, await v.call(kind))
        except ApiError as e:
            s.event("SampleError", {"message": str(e)})
        except (asyncio.TimeoutError, OSError, Exception) as e:
            failed.append(e)
    next_t = loop.time()
    while not stop.is_set():
        if failed or v.reader.done():
            raise ConnectionError(str(failed[0]) if failed else "connection closed")
        if len(busy) < 3:
            t = asyncio.create_task(one()); busy.add(t); t.add_done_callback(busy.discard)
        next_t = max(next_t + 1 / fps, loop.time() - 1 / fps)
        await asyncio.sleep(max(0, next_t - loop.time()))
    if busy:
        await asyncio.wait(busy, timeout=2)


async def poll_expressions(v, s, stop):
    """Stable VTS has no ExpressionToggledEvent (beta only), so diff the state list 10 times a second."""
    while not stop.is_set():
        m = await v.call("ExpressionStateRequest", {"details": False})
        now = {e["file"]: e["active"] for e in m["data"]["expressions"]}
        if s.expr is None:
            s.event("ExpressionInitial", {"active": [k for k, a in now.items() if a]}, m["timestamp"] / 1000)
        else:
            for k, a in now.items():
                if s.expr.get(k, False) != a:
                    s.event("ExpressionToggledEvent", {"expressionFile": k, "active": a, "polled": True}, m["timestamp"] / 1000)
        s.expr = now
        await asyncio.sleep(0.1)


async def record(a, folder, stop):
    s, audio, stream, first, meta = Session(folder), None, None, True, {}
    try:
        while not stop.is_set():
            v = None
            try:
                v = await connect(a.url, s.on_event)
                model = (await v.call("CurrentModelRequest"))["data"]
                if first:
                    meta = {"version": 1, "started": time.time(), "model": model, "physics": (await v.call("GetCurrentModelPhysicsRequest"))["data"],
                            "stats": (await v.call("StatisticsRequest"))["data"], "expressions": (await v.call("ExpressionStateRequest", {"details": True}))["data"].get("expressions", [])}
                    if not model["modelLoaded"]:
                        raise Failure("no-model", "VTube Studio has no model loaded", "load a model in VTube Studio")
                    if a.mic != "none":
                        import sounddevice as sd
                        dev = int(a.mic) if a.mic and a.mic.isdigit() else a.mic
                        rate = int(sd.query_devices(dev, "input")["default_samplerate"])
                        audio = Audio(folder, rate, 1)
                        stream = sd.RawInputStream(samplerate=rate, device=dev, channels=1, dtype="int16", callback=audio.callback)
                        stream.start()
                        meta["audio"] = {"rate": rate, "device": sd.query_devices(dev, "input")["name"]}
                    (folder / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf8")
                    say(f"● recording {model['modelName']} → {folder}\n  stop with Enter, or `forge record --stop` in another terminal")
                    first = False
                    if a.seconds:
                        asyncio.get_running_loop().call_later(a.seconds, stop.set)
                else:
                    s.event("RecorderReconnected", {})
                    say("\nreconnected")
                native = []
                for name, cfg in EVENTS.items():
                    try:
                        await v.call("EventSubscriptionRequest", {"eventName": name, "subscribe": True, "config": cfg})
                        native.append(name)
                    except ApiError as e:
                        s.event("Unsupported", {"event": name, "message": str(e)})
                jobs = [poll(v, s, "out", "Live2DParameterListRequest", a.fps, stop), poll(v, s, "in", "InputParameterListRequest", a.input_fps, stop),
                        poll_expressions(v, s, stop), status(s, meta['started'], stop)]
                tasks = [asyncio.create_task(j) for j in jobs]
                done, rest = await asyncio.wait(tasks, return_when=asyncio.FIRST_EXCEPTION)
                for t in rest:
                    t.cancel()
                await asyncio.gather(*rest, return_exceptions=True)
                for t in done:
                    t.result()
            except (OSError, asyncio.TimeoutError, Exception) as e:
                if stop.is_set() and not first:
                    break
                if first:
                    raise Failure("vts-unreachable", f"cannot record from {a.url}: {e or type(e).__name__}", "start VTube Studio and turn on 'Start API' in its settings")
                s.event("RecorderDisconnected", {"message": str(e)})
                say(f"\nconnection lost: {e}; reconnecting in 1 s (audio keeps recording)")
                await asyncio.sleep(1)
            finally:
                if v:
                    await v.ws.close()
    finally:
        if stream:
            stream.stop(); stream.close()
        if audio:
            audio.close()
        s.close()
        if meta:
            meta.update(ended=time.time(), samples=s.count, ranges=s.ranges, longestGap=s.gap, audioOverflows=audio.overflows if audio else 0)
            (folder / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf8")
            n = meta["ended"] - meta["started"]
            say("")
            print(json.dumps({"session": str(folder), "seconds": round(n, 1), "samplesPerSecond": round(s.count["out"] / n, 1),
                              "longestGapMs": round((s.gap or 0) * 1000), "audioOverflows": meta["audioOverflows"]}, ensure_ascii=False), flush=True)


async def status(s, t0, stop):
    prev = s.count["out"]
    while not stop.is_set():
        await asyncio.sleep(1)
        s.frames.flush()
        if (s.folder / "STOP").exists():
            (s.folder / "STOP").unlink()
            stop.set()
        n = s.count["out"] - prev; prev = s.count["out"]
        e = int(time.time() - t0)
        say(f"\r  {e // 60:02d}:{e % 60:02d}  {n} samples/s ", end="")


async def main(a):
    import signal
    folder = Path(a.out).expanduser() / time.strftime("%Y%m%d-%H%M%S")
    folder.mkdir(parents=True)
    stop, loop = asyncio.Event(), asyncio.get_running_loop()
    signal.signal(signal.SIGINT, lambda *_: loop.call_soon_threadsafe(stop.set))
    signal.signal(signal.SIGTERM, lambda *_: loop.call_soon_threadsafe(stop.set))
    def enter():  # Ctrl+C is not always forwarded from a WSL terminal to a Windows process
        if sys.stdin and sys.stdin.readline():
            loop.call_soon_threadsafe(stop.set)
    threading.Thread(target=enter, daemon=True).start()
    try:
        await record(a, folder, stop)
    finally:
        if not (folder / "meta.json").exists():  # never started: leave no empty session behind
            for f in folder.iterdir():
                f.unlink()
            folder.rmdir()


def stop_running(out):
    live = [f for f in out.glob("*/meta.json") if "ended" not in json.loads(f.read_text(encoding="utf8"))]
    if not live:
        raise Failure("not-recording", f"no recording is running in {out}")
    folder = max(live).parent
    (folder / "STOP").touch()
    for _ in range(50):
        time.sleep(0.2)
        if "ended" in json.loads((folder / "meta.json").read_text(encoding="utf8") or "{}"):
            return {"session": str(folder)}
    (folder / "STOP").unlink(missing_ok=True)
    raise Failure("no-answer", f"the recorder of {folder} does not answer; it may have crashed")


def microphones():
    import sounddevice as sd
    return [{"id": i, "name": d["name"], "api": sd.query_hostapis(d["hostapi"])["name"], "default": i == sd.default.device[0]}
            for i, d in enumerate(sd.query_devices()) if d["max_input_channels"]]


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf8"); sys.stderr.reconfigure(encoding="utf8")
    q = argparse.ArgumentParser(prog="forge record", description="Record VTube Studio's parameters, events and a microphone.")
    q.add_argument("--mic", help="device id or name; 'none' records no sound (default: the system's default device)"); q.add_argument("--list-mics", action="store_true")
    q.add_argument("--out", default=str(Path.home() / "Videos" / "vts-rec"), help="folder that gets one subfolder per recording (default: %(default)s)")
    q.add_argument("--seconds", type=float, help="stop after this long"); q.add_argument("--stop", action="store_true", help="stop the recording that is running")
    q.add_argument("--fps", type=float, default=60, help="model parameter samples per second"); q.add_argument("--input-fps", type=float, default=30, help="tracking input samples per second")
    q.add_argument("--url", default="ws://127.0.0.1:8001", help="VTube Studio's API address")
    a = q.parse_args()
    if a.stop:
        print(json.dumps(stop_running(Path(a.out).expanduser()), ensure_ascii=False))
    elif a.list_mics:
        print(json.dumps({"microphones": microphones()}, ensure_ascii=False, indent=1))
    else:
        asyncio.run(main(a))
