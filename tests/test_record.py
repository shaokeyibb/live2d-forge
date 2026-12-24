"""Fake VTube Studio + recorder + take conversion end to end: accuracy, events, reconnect after a dropped connection, audio clock."""
import asyncio, json, math, os, subprocess, sys, time, types
from pathlib import Path
import pytest
websockets = pytest.importorskip("websockets")
from live2d_forge.perform import record as rec
from live2d_forge.perform.take import convert
SECS = 14; f = lambda t: 30 * math.sin(t * 5)
async def session(tmp):
    T0 = time.time(); drops = []; seen = set()
    async def serve(ws):
        n = len(drops); drops.append(0); authed = False
        async def push():
            await asyncio.sleep(2)
            await ws.send(json.dumps(dict(messageType="HotkeyTriggeredEvent", requestID="x", timestamp=int(time.time() * 1000), data=dict(hotkeyName="hk"))))
            if n == 0: await asyncio.sleep(3); await ws.close()
        p = asyncio.create_task(push())
        async for text in ws:
            m = json.loads(text); k = m["messageType"]; seen.add(k); now = time.time(); kind = k.replace("Request", "Response"); d = {}
            if k == "AuthenticationTokenRequest": d = dict(authenticationToken="tok")
            elif k == "AuthenticationRequest": authed = m["data"]["authenticationToken"] == "tok"; d = dict(authenticated=authed, reason="")
            elif not authed: kind, d = "APIError", dict(errorID=8, message="unauth")
            elif k == "CurrentModelRequest": d = dict(modelLoaded=True, modelName="M")
            elif k == "ExpressionStateRequest": d = dict(expressions=[dict(file="a.exp3.json", active=now - T0 > 8)])
            elif k == "EventSubscriptionRequest" and m["data"]["eventName"] == "ExpressionToggledEvent": kind, d = "APIError", dict(errorID=1, message="unknown event")
            elif k == "Live2DParameterListRequest": d = dict(modelLoaded=True, parameters=[dict(name="ParamAngleX", value=f(now), min=-30, max=30, defaultValue=0)] + [dict(name=f"P{i}", value=0, min=0, max=1, defaultValue=0) for i in range(230)])
            elif k == "InputParameterListRequest": d = dict(modelLoaded=True, customParameters=[], defaultParameters=[dict(name="FaceAngleX", value=f(now), min=-30, max=30, defaultValue=0)])
            await ws.send(json.dumps(dict(messageType=kind, requestID=m["requestID"], timestamp=int(now * 1000), data=d)))
        p.cancel()
    async with websockets.serve(serve, "127.0.0.1", 0, max_size=None) as srv:
        port = srv.sockets[0].getsockname()[1]
        p = await asyncio.create_subprocess_exec(sys.executable, rec.__file__, "--url", f"ws://127.0.0.1:{port}", "--mic", "none", "--out", str(tmp), "--seconds", str(SECS), env={**os.environ, "VTS_REC_TOKEN": str(tmp / "tok")}, stdout=subprocess.PIPE)
        result = json.loads((await p.communicate())[0]); assert p.returncode == 0
    S = Path(result["session"]); meta = json.load(open(S / "meta.json"))
    # Synthetic sound card, 200 ppm fast, through the real writer.
    a = rec.Audio(S, 48000, 1); w0 = meta["started"]; real = time.time; a_t = types.SimpleNamespace(currentTime=0, inputBufferAdcTime=0)
    for i in range(SECS * 100): rec.time.time = lambda i=i: w0 + i * .01 / 1.0002; a.callback(bytes(960), 480, a_t, None)
    rec.time.time = real; a.close()
    convert(S)
    m = json.load(open(S / "take.motion3.json")); tl = json.load(open(S / "timeline.json")); seg = next(c for c in m["Curves"] if c["Id"] == "ParamAngleX")["Segments"]
    down = [e["t"] for e in tl["events"] if e["type"] == "RecorderDisconnected"][0]
    err = [abs(v - f(w0 + t / 1.0002)) for t, v in zip(seg[3::3], seg[4::3]) if not down - .2 < t < down + 1.6]
    print("max err %.3f of 60 range, mean %.3f; rate %.6f; samples %s" % (max(err), sum(err) / len(err), tl["clockRate"], meta["samples"]))
    kinds = [e["type"] for e in tl["events"]]; print(sorted(set(kinds)))
    assert max(err) < 1.5 and abs(tl["clockRate"] - 1 / 1.0002) < 1e-5 and kinds.count("HotkeyTriggeredEvent") == 2 and "RecorderReconnected" in kinds
    x = [e for e in tl["events"] if e["type"] == "ExpressionToggledEvent"]; assert len(x) == 1 and abs(x[0]["t"] + w0 - T0 - 8) < .3, x


def test_record_and_convert(tmp_path):
    asyncio.run(session(tmp_path))


def test_without_vtube_studio(tmp_path):
    r = subprocess.run([sys.executable, rec.__file__, "--url", "ws://127.0.0.1:9", "--mic", "none", "--out", str(tmp_path), "--seconds", "1"], capture_output=True, text=True, stdin=subprocess.DEVNULL)
    assert r.returncode == 1 and json.loads(r.stdout)["error"]["code"] == "vts-unreachable" and not list(tmp_path.iterdir())
