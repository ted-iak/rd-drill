#!/usr/bin/env python3
"""
RD Drill Deck - solo operator for FPVTrackside's Dummy timer.

Plays the part of the human operator: for each heat it fires the Dummy
timer's Alt+Numpad keys to simulate pilots lapping, and secretly works one
fault into the heat (a ghost lap, a missed lap, a crash, a timer blackout,
crossed lanes ...). When the heat ends it tells you what it did and checks
whether you corrected it.

Requirements
  * Windows, Python 3.8+ (standard library only).
  * FPVTrackside with the Dummy timer: "Generate Random Laps" OFF,
    "Generate From Keyboard Shortcuts" ON (default).
  * Optional but recommended: FPVTrackside's web server on
    (Settings -> Web -> Auto start HTTP Server). The script then detects race
    start/end, pilot names and lap count by itself, and grades your fixes.
    Reading the API needs no login from the same machine.

Usage
  python solo_operator.py                 # watch FPVTrackside, run every heat
  python solo_operator.py --level 3       # harder faults
  python solo_operator.py --test-keys     # fire one lap on slot 0 to check setup
  python solo_operator.py --no-api --pilots 4 --laps 3   # no web server
  python solo_operator.py --dry-run --no-api --pilots 4  # print the plan only
  python solo_operator.py --check         # is everything set up?
  python solo_operator.py --setup-drill   # race-setup drill: build an event, get graded
  python solo_operator.py --regrade       # grade the same brief again

Keep the FPVTrackside window in front while a heat runs: the key presses go to
whatever window has focus, so the script skips them if anything else does.
"""
import argparse, json, random, sys, time, urllib.request, urllib.error
from datetime import datetime

# ---------------------------------------------------------------- keys ----
IS_WIN = sys.platform.startswith("win")
if IS_WIN:
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    VK_MENU, VK_NUMPAD0, KEYUP = 0x12, 0x60, 0x0002

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    class _U(ctypes.Union):
        _fields_ = [("ki", KEYBDINPUT), ("pad", ctypes.c_byte * 32)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", _U)]

    def _key(vk, up=False):
        i = INPUT(type=1)
        i.u.ki = KEYBDINPUT(vk, 0, KEYUP if up else 0, 0, 0)
        user32.SendInput(1, ctypes.byref(i), ctypes.sizeof(INPUT))

    def foreground_title():
        h = user32.GetForegroundWindow()
        n = user32.GetWindowTextLengthW(h)
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(h, buf, n + 1)
        return buf.value


def press(slot, args):
    """Alt+Numpad<slot>. Dummy polls the keyboard every 100 ms, so hold ~180 ms."""
    if args.dry_run or not IS_WIN:
        return True
    title = foreground_title()
    if args.window.lower() not in title.lower():
        print(f"   ! skipped a key press: '{title or 'unknown window'}' has focus, not FPVTrackside")
        return False
    _key(VK_MENU); _key(VK_NUMPAD0 + slot)
    time.sleep(0.18)
    _key(VK_NUMPAD0 + slot, up=True); _key(VK_MENU, up=True)
    return True


# ----------------------------------------------------------------- api ----
class Api:
    def __init__(self, base):
        self.base = base.rstrip("/") + "/api/v1"

    def get(self, path):
        with urllib.request.urlopen(self.base + path, timeout=3) as r:
            return json.loads(r.read().decode("utf-8"))

    def alive(self):
        try:
            self.get("/race-control"); return True
        except Exception:
            return False


# ------------------------------------------------------------- faults -----
# Each fault edits the heat's plan: a list of [time_s, slot, tag] presses.
# The text after the heat says what happened and what a good RD does.

def pick(p, c, need=3):
    """A slot no other fault has touched, with at least `need` crossings left."""
    ok = [s for s in c["slots"] if s not in c["used"] and sum(1 for e in p if e[1] == s) >= need]
    s = random.choice(ok) if ok else max(c["slots"], key=lambda x: sum(1 for e in p if e[1] == x))
    c["used"].add(s)
    return s


def f_clean(p, c):
    return None

def f_ghost(p, c):
    s = pick(p, c)
    laps = [e for e in p if e[1] == s]
    if len(laps) < 3: return None
    k = random.randint(1, max(1, len(laps) - 2))
    gap = max(c["minlap"] + 0.5, c["lap"] * random.uniform(0.3, 0.55))   # must beat the min-lap filter
    t = laps[k][0] + gap
    p.append([t, s, "ghost"])
    return dict(kind="ghost", slot=s, t=t,
                what=f"Ghost lap: an extra crossing about {t - laps[k][0]:.1f} s after a real lap.",
                fix="Throw out the false crossing (Ctrl-click the impossible lap).")

def f_missed(p, c):
    s = pick(p, c)
    laps = [e for e in p if e[1] == s]
    if len(laps) < 3: return None
    k = random.randint(1, len(laps) - 2) if len(laps) > 2 else len(laps) - 1
    e = laps[k]; p.remove(e)
    return dict(kind="missed", slot=s, t=e[0],
                what=f"Missed lap: the timer swallowed a crossing at {e[0]:.1f} s.",
                fix="Confirm by spotter/video, then add the lap at about that time.")

def f_intermittent(p, c):
    s = pick(p, c)
    laps = [e for e in p if e[1] == s]
    if len(laps) < 3: return None
    gone = laps[2::2]
    for e in gone: p.remove(e)
    return dict(kind="intermittent", slot=s, t=gone[0][0] if gone else 0, n=len(gone), times=[e[0] for e in gone],
                what=f"Intermittent lane: every other lap from lap 2 dropped ({len(gone)} missing).",
                fix="Add the missing laps after the heat, and check the quad's VTX (pit mode / power) before its next heat.")

def f_crash(p, c):
    s = pick(p, c)
    laps = [e for e in p if e[1] == s]
    if len(laps) < 3: return None
    k = random.randint(1, max(1, len(laps) - 2))
    for e in laps[k + 1:]: p.remove(e)
    return dict(kind="crash", slot=s, t=laps[k][0],
                what=f"Crash out: pilot went down after {laps[k][0]:.1f} s and stopped lapping.",
                fix="Nothing to correct: laps completed stand. No retrieval until the heat is over and everything is disarmed.")

def f_blackout(p, c):
    t0 = c["dur"] * random.uniform(0.25, 0.45); t1 = t0 + random.uniform(15, 25)
    gone = [e for e in p if t0 <= e[0] < t1]
    for e in gone: p.remove(e)
    return dict(kind="blackout", slot=None, t=t0, t1=t1, n=len(gone),
                what=f"Timer blackout: every lane went silent from {t0:.0f} s to {t1:.0f} s ({len(gone)} crossings lost).",
                fix="Decide quickly: re-fly (usual), or reconstruct from video under a pre-announced rule. Announce it.")

def f_crossed(p, c):
    if len(c["slots"]) < 2: return f_missed(p, c)
    a, b = random.sample(c["slots"], 2)
    c["used"].update((a, b))
    for e in [e for e in p if e[1] == b][1:]: p.remove(e)          # b crashes after the holeshot
    for e in [e for e in p if e[1] == a][1:]: e[1] = b             # a's laps land on b's lane
    return dict(kind="crossed", slot=a, slot2=b, t=0,
                what=f"Crossed lanes: slot {a}'s pilot kept flying but their laps landed on slot {b}, whose pilot crashed at the start.",
                fix="Spot the 'crashed pilot still scoring' tell. After the heat move the laps across (invalidate on one, add on the other) and fix the channel/VTX cause.")

LEVELS = {1: [f_clean, f_ghost, f_missed, f_crash],
          2: [f_clean, f_ghost, f_missed, f_crash, f_intermittent, f_blackout],
          3: [f_ghost, f_missed, f_intermittent, f_blackout, f_crossed]}


def build_plan(n, laps, lap_s, spread, level, minlap=0.0):
    slots = list(range(n))
    plan = []
    for s in slots:
        pace = lap_s * random.uniform(0.9, 1.12)
        t = random.uniform(3.0, 6.0)                       # holeshot
        plan.append([t, s, "lap"])
        for _ in range(laps):
            t += max(lap_s * 0.6, random.gauss(pace, spread * 0.35))
            plan.append([t, s, "lap"])
    ctx = dict(slots=slots, dur=max(e[0] for e in plan), lap=lap_s, minlap=minlap, used=set())
    faults = [random.choice(LEVELS[level])(plan, ctx)]
    if level == 3 and random.random() < 0.35:              # sometimes two at once
        f2 = random.choice([f_ghost, f_missed, f_crash])(plan, ctx)
        faults.append(f2)
    plan.sort(key=lambda e: e[0])
    return plan, [f for f in faults if f]


# ------------------------------------------------------------ grading -----
def grade(api, race_id, faults, presses, names):
    """Match our key presses to FPVTrackside's crossings and check the fixes."""
    try:
        dets = api.get(f"/races/{race_id}/detections")
    except Exception as e:
        print(f"   (could not read crossings to grade: {e})"); return
    lap_dets = [d for d in dets if d.get("isLapEnd")]
    dummy = [d for d in lap_dets if d.get("timingSystemType") != "Manual"]

    def hit(t):
        # Dummy stamps a crossing at its next 100 ms keyboard poll after the press.
        c = [d for d in dummy if -0.15 <= d["raceTimeMs"] / 1000 - t <= 0.45]
        return min(c, key=lambda d: abs(d["raceTimeMs"] / 1000 - t - 0.1)) if c else None

    votes = {}
    for t, s, tag in presses:
        d = hit(t)
        if d and tag == "lap":
            v = votes.setdefault(s, {}); v[d["pilotId"]] = v.get(d["pilotId"], 0) + 1
    slot_pilot = {s: max(v, key=v.get) for s, v in votes.items()}
    who = lambda s: names.get(slot_pilot.get(s), f"slot {s}")

    def manual_near(pid, t, tol=4.0):
        return [d for d in lap_dets if d["pilotId"] == pid and d.get("timingSystemType") == "Manual"
                and d.get("valid") and abs(d["raceTimeMs"] / 1000 - t) <= tol]

    for f in faults:
        k, s = f["kind"], f.get("slot")
        pid = slot_pilot.get(s)
        if k == "ghost":
            g = [t for t, ps, tag in presses if tag == "ghost" and ps == s]
            d = hit(g[0]) if g else None
            if d is None:
                print(f"   (ghost on {who(s)} not found in the crossings; was FPVTrackside focused?)")
            elif not d.get("valid") and d.get("validityType") == "Auto":
                print(f"   Graded: ghost on {who(s)} was filtered by FPVTrackside itself (min lap time), not by you")
            else:
                ok = not d.get("valid")
                print(f"   Graded: ghost on {who(s)} {'was thrown out  [OK]' if ok else 'still counts  [MISSED]'}")
        elif k == "missed" and pid:
            ok = bool(manual_near(pid, f["t"]))
            print(f"   Graded: missed lap for {who(s)} {'was added back  [OK]' if ok else 'not added  [MISSED]'}")
        elif k == "intermittent" and pid:
            got = sum(1 for t in f["times"] if manual_near(pid, t))
            print(f"   Graded: {got} of {f['n']} dropped laps added back for {who(s)}  [{'OK' if got == f['n'] else 'PARTIAL' if got else 'MISSED'}]")
        elif k == "crash" and pid:
            extra = [d for d in lap_dets if d["pilotId"] == pid and d.get("timingSystemType") == "Manual"]
            print(f"   Graded: {who(s)} {'no laps invented  [OK]' if not extra else 'had laps added after crashing  [OVER-CORRECTED]'}")
        elif k == "blackout":
            added = [d for d in lap_dets if d.get("timingSystemType") == "Manual"
                     and f["t"] - 2 <= d["raceTimeMs"] / 1000 <= f["t1"] + 2]
            print(f"   Graded: {len(added)} of {f['n']} lost crossings re-entered. (A re-fly is also a correct answer.)")
        else:
            print(f"   (no automatic grade for {k}; check it by eye)")
    if slot_pilot:
        print("   Slots: " + ", ".join(f"{s}={who(s)}" for s in sorted(slot_pilot)))


# --------------------------------------------------------------- main -----
def run_heat(args, api):
    """Wait for a race to start, fly it, then debrief. Returns False to stop."""
    names, race_id, n, laps = {}, None, args.pilots, args.laps
    if api:
        while True:
            st = api.get("/race-control")
            if st["state"] == "running": break
            time.sleep(0.1)
        start = time.time() - st["elapsedSeconds"]
        race = st.get("currentRace") or {}
        race_id = race.get("id")
        pilots = race.get("pilots") or []
        names = {p["pilotId"]: p["name"] for p in pilots}
        n = len(pilots) or n
        laps = race.get("targetLaps") or laps
        print(f"\n>> {race.get('name', 'Race')} started: {', '.join(names.values())}. Fault hidden. Fly it.")
    else:
        input(f"\n>> {n} pilots, {laps} laps armed. Press Enter as you start the race, then click into FPVTrackside... ")
        start = time.time()

    minlap = 0.0
    if api:
        try: minlap = float(api.get("/event").get("minLapTimeSeconds") or 0)
        except Exception: pass
    plan, faults = build_plan(n, laps, args.lap, args.spread, args.level, minlap)
    if args.dry_run:
        for t, s, tag in plan: print(f"   {t:6.1f}s  slot {s}  {tag}")

    presses, last_poll, stopped = [], 0.0, False
    for t, s, tag in plan:
        while not stopped and time.time() - start < t:
            time.sleep(0.02)
            if api and time.time() - last_poll > 0.5:
                last_poll = time.time()
                try:
                    stopped = api.get("/race-control")["state"] != "running"
                except Exception:
                    pass
        if stopped:
            print("   Race stopped."); break
        sent_at = time.time() - start
        if press(s, args):
            presses.append((sent_at, s, tag))

    if api:
        while api.get("/race-control")["state"] == "running":
            time.sleep(0.5)

    print("\n== What happened")
    for f in faults:
        print(f" * {f['what']}\n   Expected: {f['fix']}")
    if not faults:
        print(" * Clean heat: nothing was wrong. Did you change anything you shouldn't have?")
    if api and race_id and not args.dry_run:
        input("\nMake your corrections in FPVTrackside, then press Enter to grade... ")
        grade(api, race_id, faults, presses, names)
    with open(args.log, "a", encoding="utf-8") as fh:
        kinds = "+".join(f["kind"] for f in faults) or "clean"
        fh.write(f"{datetime.now():%Y-%m-%d %H:%M},{n} pilots,level {args.level},{kinds}\n")

# ------------------------------------------------------ setup check -----
def setup_check(args):
    """--check: is everything in place for the drills?"""
    ok = True
    def line(good, text, fix=""):
        nonlocal ok
        ok &= good
        print(f" {'OK ' if good else 'FIX'}  {text}" + (f"\n       -> {fix}" if fix and not good else ""))
    print("Checking the drill setup...\n")
    line(sys.version_info >= (3, 8), f"Python {sys.version.split()[0]}", "Install Python 3.8 or newer.")
    line(IS_WIN, f"Operating system: {sys.platform}", "Key presses only work on Windows; setup and grading still work.")
    api = Api(args.host)
    if not api.alive():
        line(False, f"FPVTrackside web API at {args.host}",
             "Settings -> Web -> tick 'Auto start HTTP Server', restart FPVTrackside. If http://localhost:8080/ "
             "loads but /api/v1/docs doesn't, your FPVTrackside is too old for the API: use --no-api.")
        return
    line(True, f"FPVTrackside web API at {args.host}")
    ev = api.get("/event")
    line(True, f"Open event: '{ev.get('name')}' ({ev.get('pilotCount')} pilots, {ev.get('laps')} laps)")
    try:
        ts = api.get("/app").get("timingSystems") or []
    except Exception:
        ts = None
    if ts is None:
        print(" ?    Timing systems: couldn't read them (needs the FPVTrackside window open).")
    else:
        dummy = [t for t in ts if t.get("type") == "Dummy"]
        others = [t.get("type") for t in ts if t.get("type") != "Dummy"]
        line(bool(dummy), "Dummy timer configured" + (f" (also: {', '.join(others)})" if others else ""),
             "Timing settings -> Add -> Dummy. Leave 'Generate random laps' off for the scripted operator.")
        if dummy:
            line(all(t.get("connected") for t in dummy), "Dummy timer connected", "Reconnect timing systems in FPVTrackside.")
    print(" --   Can't check from here: 'Generate random laps' must be OFF, and keyboard shortcuts ON (default).")
    print("      Run --test-keys once to prove the key presses reach FPVTrackside.")
    print("\nAll set." if ok else "\nFix the items marked FIX, then run --check again.")


# ------------------------------------------------- race setup drill -----
CALLSIGNS = ["Ashfall", "Barnstorm", "Bitflip", "Cobalt", "Dervish", "Draftline", "Ember", "Flux", "Gatecrash",
             "Halyard", "Ironwood", "Jetsam", "Kestrel", "Lumen", "Mesa", "Nitro", "Overpass", "Pinwheel", "Quill",
             "Ricochet", "Sidewinder", "Tumbleweed", "Updraft", "Vortex", "Wren", "Yucca", "Zephyr", "Arroyo",
             "Chamisa", "Petrichor", "Redline", "Sunspot"]


def make_brief(args):
    chans = [c.strip().upper() for c in args.channels.split(",")]
    names = random.sample(CALLSIGNS, random.randint(5, 9) + random.randint(4, 8))
    nn = random.randint(5, 9)
    brief = dict(laps=args.laps, channels=chans, packs_q=args.packs_q, packs_f=args.packs_f,
                 pack_limit=args.packs_q + args.packs_f, novice=sorted(names[:nn]), pro=sorted(names[nn:]),
                 heat_minutes=args.heat_minutes, made=f"{datetime.now():%Y-%m-%d %H:%M}")
    if random.random() < 0.7:                                     # one pilot whose VTX can't do one channel
        brief["vtx_limit"] = {"pilot": random.choice(names), "cannot": random.choice(chans)}
    return brief


def print_brief(b):
    n = len(b["novice"]) + len(b["pro"])
    print(f"""
================ RACE SETUP DRILL ({b['made']}) ================
Club race day, {n} pilots in two classes. Build it in FPVTrackside by hand.

1. Create a NEW empty event (File/Events -> new), and open it.
2. Event settings: {b['laps']} laps per race. Channels: {' '.join(b['channels'])} only.
   Pack limit: {b['pack_limit']} ({b['packs_q']} qualifying + {b['packs_f']} finals packs per pilot).
3. Add these pilots:
   Novice ({len(b['novice'])}): {', '.join(b['novice'])}
   Pro    ({len(b['pro'])}): {', '.join(b['pro'])}
4. Build qualifying ROUND 1 only:
   - every pilot flies exactly once;
   - novices and pros never share a heat (one round or one per class, your call);
   - as few heats as possible, sizes balanced, nobody flies alone;
   - no channel used twice in a heat.""")
    if b.get("vtx_limit"):
        v = b["vtx_limit"]
        print(f"""5. At check-in, {v['pilot']} tells you their VTX can't tune to {v['cannot']}.""")
    print("=" * 66)


def grade_setup(api, b):
    try:
        m = api.get("/meeting?laps=false")
    except Exception as e:
        print(f"Couldn't read the event: {e}"); return
    ev, score, total = m.get("event") or {}, 0, 0
    def item(good, text, why=""):
        nonlocal score, total
        total += 1; score += bool(good)
        print(f" {'OK  ' if good else 'MISS'} {text}" + (f"  ({why})" if why and not good else ""))

    print(f"\n== Grading event '{ev.get('name')}'")
    item(ev.get("laps") == b["laps"], f"{b['laps']} laps", f"event has {ev.get('laps')}")
    have = sorted(c.get("label", "").upper() for c in ev.get("channels") or [])
    item(have == sorted(b["channels"]), f"channels {' '.join(b['channels'])}", f"event has {' '.join(have) or 'none'}")
    item(ev.get("packLimit") == b["pack_limit"], f"pack limit {b['pack_limit']}", f"event has {ev.get('packLimit')}")

    cls = {n.lower(): "Novice" for n in b["novice"]}; cls.update({n.lower(): "Pro" for n in b["pro"]})
    nice = {n.lower(): n for n in b["novice"] + b["pro"]}
    nm = lambda xs: ", ".join(nice.get(x, x) for x in xs)
    in_event = {p["name"].strip().lower() for p in m.get("pilots") or []}
    missing = [n for n in cls if n not in in_event]
    extra = [p for p in in_event if p not in cls]
    item(not missing, f"all {len(cls)} pilots added", "missing: " + nm(missing))
    if extra: print(f"      note: pilots not on the brief are in the event: {', '.join(sorted(extra))}")

    races = [r for r in m.get("races") or [] if r.get("state") == "pending" and r.get("pilots")]
    if not races:
        item(False, "round 1 heats built", "no unflown races with pilots found"); print(f"\nScore {score}/{total}"); return
    seats = [(r, p["name"].strip().lower(), (p.get("channel") or {}).get("label", "").upper()) for r in races for p in r["pilots"]]
    count = {}
    for _, n, _ in seats: count[n] = count.get(n, 0) + 1
    twice = [n for n, c in count.items() if c > 1]
    unseated = [n for n in cls if n not in count]
    item(not twice and not unseated, "every pilot flies exactly once",
         "; ".join(x for x in [("twice: " + nm(twice)) if twice else "", ("not seated: " + nm(unseated)) if unseated else ""] if x))

    mixed, dup, offset, sizes = [], [], [], {"Novice": [], "Pro": []}
    for r in races:
        rc = {cls.get(p["name"].strip().lower(), "?") for p in r["pilots"]}
        if len(rc - {"?"}) > 1: mixed.append(r.get("name"))
        labels = [(p.get("channel") or {}).get("label", "").upper() for p in r["pilots"]]
        if len(labels) != len(set(labels)): dup.append(r.get("name"))
        offset += [f"{r.get('name')}:{l}" for l in labels if l not in b["channels"]]
        k = (rc - {"?"}).pop() if len(rc - {"?"}) == 1 else None
        if k: sizes[k].append(len(r["pilots"]))
    item(not mixed, "no heat mixes novices and pros", "mixed: " + ", ".join(mixed))
    item(not dup, "no channel used twice in a heat", "in: " + ", ".join(dup))
    item(not offset, "only the brief's channels used", ", ".join(offset))
    seat_max = len(b["channels"])
    for k, roster in (("Novice", b["novice"]), ("Pro", b["pro"])):
        s = sizes[k]
        need = -(-len(roster) // seat_max)
        good = s and len(s) == need and max(s) - min(s) <= 1 and min(s) >= 2
        item(good, f"{k}: {need} balanced heats for {len(roster)} pilots",
             f"you have heats of {sorted(s, reverse=True) or 'none'}")
    v = b.get("vtx_limit")
    if v:
        got = [c for _, n, c in seats if n == v["pilot"].lower()]
        item(got and v["cannot"] not in got, f"{v['pilot']} not on {v['cannot']}", f"seated on {', '.join(got) or 'nothing'}")

    heats = sum(-(-len(x) // seat_max) for x in (b["novice"], b["pro"]))
    hrs = heats * b["packs_q"] * b["heat_minutes"] / 60
    print(f"\nScore {score}/{total}")
    print(f"Planning check: {heats} heats per round x {b['packs_q']} qualifying rounds = {heats * b['packs_q']} heats;"
          f" at about {b['heat_minutes']:g} min each that's {hrs:.1f} h before finals.")
    if hrs > 6:
        print("  That's a long day. Would fewer qualifying rounds, or a hard turnaround target, fit your venue?")


def setup_drill(args):
    api = Api(args.host)
    if not api.alive():
        sys.exit(f"The setup drill needs FPVTrackside's web API at {args.host}. Run --check for help.")
    if args.regrade:
        try:
            b = json.load(open(args.brief, encoding="utf-8"))
        except OSError:
            sys.exit(f"No saved brief at {args.brief}. Start one with --setup-drill.")
    else:
        b = make_brief(args)
        json.dump(b, open(args.brief, "w", encoding="utf-8"), indent=1)
    print_brief(b)
    while True:
        a = input("\nPress Enter to grade what you've built (q to quit)... ").strip().lower()
        if a == "q": break
        grade_setup(api, b)



def main():
    ap = argparse.ArgumentParser(description="Automated race operator for FPVTrackside's Dummy timer.")
    ap.add_argument("--host", default="http://localhost:8080", help="FPVTrackside web server")
    ap.add_argument("--no-api", action="store_true", help="don't use the web server")
    ap.add_argument("--pilots", type=int, default=4, help="pilots per heat (no-api mode)")
    ap.add_argument("--laps", type=int, default=3, help="laps per race (no-api mode)")
    ap.add_argument("--lap", type=float, default=15.0, help="typical lap time, seconds")
    ap.add_argument("--spread", type=float, default=3.0, help="lap time variation, seconds")
    ap.add_argument("--level", type=int, choices=[1, 2, 3], default=2)
    ap.add_argument("--window", default="FPVTrackside", help="text in the FPVTrackside window title")
    ap.add_argument("--log", default="drill_log.csv")
    ap.add_argument("--seed", type=int)
    ap.add_argument("--dry-run", action="store_true", help="print the plan, press nothing")
    ap.add_argument("--test-keys", action="store_true", help="press Alt+Numpad0 once after 5 s")
    g = ap.add_argument_group("setup")
    g.add_argument("--check", action="store_true", help="check that the drill setup is ready")
    g.add_argument("--setup-drill", action="store_true", help="new race-setup brief: build it, then get graded")
    g.add_argument("--regrade", action="store_true", help="grade against the saved brief again")
    g.add_argument("--brief", default="setup_brief.json", help="where the brief is saved")
    g.add_argument("--channels", default="R1,R3,R6,R8", help="channel set for the brief")
    g.add_argument("--packs-q", type=int, default=24, help="qualifying packs per pilot")
    g.add_argument("--packs-f", type=int, default=6, help="finals packs per pilot")
    g.add_argument("--heat-minutes", type=float, default=3.0, help="minutes per heat incl. turnaround")
    args = ap.parse_args()
    if args.seed is not None: random.seed(args.seed)

    if args.check:
        return setup_check(args)
    if args.setup_drill or args.regrade:
        return setup_drill(args)

    if not IS_WIN and not args.dry_run:
        sys.exit("Key presses only work on Windows. Use --dry-run to see the plan.")
    if args.test_keys:
        print("Start a race in FPVTrackside and click into its window. Pressing Alt+Numpad0 in 5 s...")
        time.sleep(5); print("sent" if press(0, args) else "not sent"); return

    api = None
    if not args.no_api:
        api = Api(args.host)
        if not api.alive():
            sys.exit(f"No FPVTrackside API at {args.host}. Turn on Settings -> Web -> Auto start HTTP Server, or use --no-api.")
        ev = api.get("/event")
        print(f"Connected to FPVTrackside: event '{ev.get('name')}', {ev.get('laps')} laps.")

    print("Ctrl+C to quit. Select a race in FPVTrackside and start it when ready.")
    try:
        while True:
            run_heat(args, api)
            if api:
                print("\nWaiting for the next race to be selected...")
                while api.get("/race-control")["state"] in ("running", "finished"):
                    time.sleep(1)
    except KeyboardInterrupt:
        print("\nBye.")
    except urllib.error.URLError as e:
        sys.exit(f"Lost FPVTrackside: {e}")


if __name__ == "__main__":
    main()
