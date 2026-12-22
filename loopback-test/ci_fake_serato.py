"""CI only: stands in for Serato on side B, drives the test fxbox, checks the report.

Usage: python ci_fake_serato.py <port of the test fxbox>
"""
import json
import sys
import time
import urllib.request

import mido

import loopback_test as lt

port = sys.argv[1]
LIT_CC = 20                      # LPD8 program 2 pad 1: a stem button


def post(path, body=None):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", json.dumps(body or {}).encode(),
                                 {"Content-Type": "application/json"})
    return urllib.request.urlopen(req, timeout=2).read()


def status():
    return json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=2).read())


for _ in range(40):
    try:
        if status().get("running"):
            break
    except Exception:
        pass
    time.sleep(1)
print("fxbox:", {k: status().get(k) for k in ("running", "error", "info")})


def session(label):
    """One run of Serato: open side B, answer each stem press with its light."""
    heard = []
    lit = {}
    out = mido.open_output(lt.find_side(mido.get_output_names(), "b"))

    def got(m):
        heard.append(m)
        if m.type == "note_on" and m.velocity and m.note in lt.STEM_NOTES:
            k = (m.channel, m.note)
            lit[k] = not lit.get(k)
            out.send(mido.Message("note_on", channel=m.channel, note=m.note, velocity=127 if lit[k] else 0))
    inp = mido.open_input(lt.find_side(mido.get_input_names(), "b"), callback=got)
    time.sleep(1)
    for _ in range(4):                       # LPD8 program 2 pad 1: a stem pad, on then off
        for v in (127, 0):
            post("/midi", {"type": "control_change", "control": LIT_CC, "value": v})
            time.sleep(0.3)
    for v in (127, 0):                       # an effect pad
        post("/midi", {"type": "note_on", "note": 39, "velocity": v})
        time.sleep(0.5)
    inp.close()
    out.close()
    print(label, "heard", len(heard), "messages, first:", [str(m) for m in heard[:6]])
    return heard


a = session("Serato 1:")
time.sleep(2)
b = session("Serato 2 (after a restart):")
time.sleep(5)
print(open(lt.REPORT, encoding="utf-8").read())
post("/api/quit")
text = open(lt.REPORT, encoding='utf-8').read()
sys.exit(0 if a and b and 'answered by a light 0' not in text else 1)
