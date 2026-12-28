"""Dark Souls III boss bot for a jailbroken PS5. Offline single-player only.

  python3 bot.py check          read-only: is the agent up, what can it see?
  python3 bot.py fight          take the pad, fight the nearest boss, give the pad back
  python3 bot.py fight --no-ai  the same without GPT-6 Luna
  python3 bot.py sim            simulated fights: tests the logic, not the game
"""
import json, math, os, random, re, socket, struct, sys, threading, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
HOST = os.environ.get("PS5_HOST", "")          # your console's address on your network
ENV = f"{HERE}/.env"                            # OPENAI_API_KEY=..., unless it is already in the environment
MODEL, NAME, KEY = "gpt-6-luna", "Luna", "OPENAI_API_KEY"
HITS = json.load(open(f"{HERE}/hits.example.json"))      # c0001: an invented boss for the tests and the simulation
if os.path.exists(f"{HERE}/hits.json"): HITS.update(json.load(open(f"{HERE}/hits.json")))      # made from your own copy by tools/extract_hits.py
LEARN = f"{HERE}/lessons.json"

L1, R1, CROSS, CIRCLE, SQUARE, R3 = 0x400, 0x800, 0x4000, 0x2000, 0x8000, 0x4

# ---------- tuning ----------
# measured on the console: a roll starts 0.09 s after the press, is safe for its first 0.43 s, and allows the next one after 0.72 s
DELAY = 0.085        # from pressing roll to being safe
SAFE = 0.43          # how long a roll is safe
LEAD = 0.14          # normal roll: press this long before a hit starts
ROLL = 0.71          # until the next action after a roll
SWING = 0.80         # until a roll is possible after a light attack
DRINK = 1.90
SIP = 1.10           # until a flask has healed; after that a hit costs less than the flask gave
REACH = 3.2          # metres at which a light attack connects
THREAT = 11.0        # farther than this, ignore swings
CHAIN = 0.50         # a second swing can be pressed this long after the first; it starts at 0.62
PLANS = {            # heal below, stamina kept for rolling, longest combo, accepted chance of his next hit coming too early
    "aggressive": (0.55, 0.38, 6, 0.30),
    "balanced": (0.62, 0.40, 4, 0.10),
    "safe": (0.70, 0.45, 2, 0.05),
}
FLICKER = (20, 9000)  # flinches played on top of a move, which carries on underneath
RETREAT = {"c5280/20010": 9.0, "c5280/20005": 4.45, "c5280/5003030": 6.6}   # keep away until this far into the move: the phase change with its
                                                # blast, and the five-hit combo, which hurts even through rolls and ends in an explosion
DELAYED = {"c5280/5003024": 6.0}                # what he throws up here comes down this long after the move began
ANSWERS = {"c5280/1003023": [(1.67, "back")], "c5280/2003014": [(0.335, "back")], "c5280/2003020": [(1.025, "left")], "c5280/5003022": [(1.56, "left")]}   # worked out from recordings: one late roll outlasts the first cut and leaves reach of the second
HUG = {"c5280/4003009": (2.8, 5.4)}             # a beam from his hands: harmless right against him, deadly at 2 m and more, between these times
UP = {500: 0.33, 510: 0.85, 520: 1.10, 560: 1.00, 530: 1.90, 550: 1.65, 590: 1.00, 591: 2.30}   # knocked about: when a roll works again
DIRS = {"left": (0, 90), "right": (255, 90), "forward": (128, 0), "back": (128, 255)}


def cover(hits, first, spare=0.055, late=0.30, pad=0.02):
    """Roll starts that keep us safe through all these hits, none before `first`, or None if rolling cannot do it.
    Prefers late rolls; goes early when that is what makes the next roll possible in time.
    late: how far into a long hit window he may still connect (up close he connects at once)."""
    if not hits: return []
    a, b = hits[0]; hi = a - spare; lo = max(first, min(b, a + late) + pad - SAFE)
    if lo > hi: return None
    for r in (hi, (hi + lo) / 2, lo):
        k = 1
        while k < len(hits) and min(hits[k][1], hits[k][0] + late) + pad <= r + SAFE: k += 1
        rest = cover(hits[k:], r + ROLL, spare, late, pad)
        if rest is not None: return [r] + rest
    return None


class Learned:
    """What each attack did to us: extra hit times, and which roll direction works."""
    def __init__(self, path=None):
        self.path = path
        self.d = json.load(open(path)) if path and os.path.exists(path) else {}

    def of(self, model, anim):
        return self.d.setdefault(f"{model}/{anim}", {"extra": [], "dirs": {}, "lead": 0.0})

    def contact(self, model, anim, windows, t, safe_until=None):
        """A hit landed at t. When it was not simply the end of a roll's safety running out, that is the moment this blade connects."""
        w = next((x for x in windows if x[0] - 0.05 <= t <= x[1]), None) or next((x for x in windows if x[0] - 0.05 <= t <= x[1] + 0.07), None)
        if w and not (safe_until is not None and w[0] < safe_until < t < safe_until + 0.10):
            c = self.of(model, anim).setdefault("contacts", []); c.append(round(t, 3)); del c[:-12]

    def quiet(self, model, anim, t, hits, risk):
        """Seconds until his next hit, `t` into an animation whose own hits are over. From how long this animation lasted
        before and how soon a hit followed; until that is known, from a careful guess."""
        runs = self.d.get(f"{model}/{anim}", {}).get("runs", [])
        guess = [[(hits[-1][1] if hits else 0.3) + 0.45, 0.55]] if len(runs) < 2 else []
        if 8700 <= anim < 8710 and len(runs) < 2: guess = [[3.2, 0.7]]           # staggered: on his knees for 3.2 s
        cap = 1.0 if len(runs) >= 6 else 0.8                                      # few samples: he may well follow up at once
        left = sorted(d - t + min(n, cap) for d, n in runs + guess if d > t)
        return left[int(risk * len(left))] if left else 0.5

    def pick(self, model, anim):
        s = self.of(model, anim)["dirs"]
        return min(DIRS, key=lambda k: ((s.get(k, [0, 0])[1] + (0.4 if k in ("left", "forward") else 0.8)) / (s.get(k, [0, 0])[0] + 1), k))

    def save(self):
        if self.path:
            json.dump(self.d, open(self.path + ".new", "w")); os.replace(self.path + ".new", self.path)


class Fighter:
    """Pure decision logic: feed it a state every tick, it answers with a pad state."""
    def __init__(self, model, learned):
        self.model, self.learned = model, learned
        self.plan = "balanced"
        self.busy = 0.0; self.combo = 0; self.rolled = {}; self.last_hp = None; self.flasks = True; self.dry = 0
        self.hold = None; self.roll = None; self.drank = None; self.key = None; self.fled = False; self.swung = 0.0; self.later = None; self.fell = None; self.log = []

    def windows(self, anim, exact=True):
        w = [list(x) for x in HITS.get(self.model, {}).get(str(anim), [])]
        w += [[t, t + 0.03] for t in self.learned.of(self.model, anim)["extra"]] if f"{self.model}/{anim}" in self.learned.d else []
        w.sort()                            # a long window running straight into a short one, or open from the start, is only his charge
        if not exact: return w
        c = self.learned.d.get(f"{self.model}/{anim}", {}).get("contacts", [])
        w = [x for x, y in zip(w, w[1:] + [[99, 99]]) if any(x[0] <= k <= x[1] for k in c) or not (x[1] - x[0] > 0.3 and (abs(y[0] - x[1]) < 0.01 or x[0] < 0.05 and y[0] < 99))]
        for x in w:                         # known to connect at one moment: dodge that, not the whole window
            at = [k for k in c if x[0] - 0.05 <= k <= x[1]] or [k for k in c if x[1] < k <= x[1] + 0.07 and not any(y[0] <= k <= y[1] for y in w)]
            if at: x[:] = [max(x[0], min(at) - 0.035), max(at) + 0.02]
        return w

    def press(self, now, buttons, busy, stick=(128, 128), ms=0.08, stick_ms=0.0):
        self.hold = (now + ms, buttons, stick, now + max(ms, stick_ms)); self.busy = now + busy
        return buttons, stick

    def took_damage(self, now, s, lost):
        if s.get("gap", 0) > 0.15: self.log.append(dict(t=round(now, 2), event="hit", anim=s["anim"], at=round(s["t"], 2), lost=lost, rolled=False, frozen=True)); return
        a, t = s["anim"], s["t"]; r = self.learned.of(self.model, a)
        if lost >= 100: self.learned.contact(self.model, a, self.windows(a, False), t, t - (now - self.roll[0]) + DELAY + SAFE if self.roll and now - self.roll[0] < 1.0 else None)
        near = [w for w in self.windows(a, False) if w[0] - 0.15 <= t <= w[1] + 0.30]
        if not near and t > 0.1 and a and lost >= 100 and f"{self.model}/{a}" not in HUG and not (self.later is None and self.fell and now - self.fell < 1.5): r["extra"] = sorted(r["extra"] + [round(max(0.0, t - 0.03), 2)])[:6]
        if self.roll and now - self.roll[0] < 1.0 and self.roll[1] == a:
            r["dirs"][self.roll[2]][1] += 1
            # hit right after pressing = pressed too late; hit long after = pressed too early
            ago = now - self.roll[0] if str(a) in HITS.get(self.model, {}) else 0.3   # magic comes in volleys: nothing to learn about timing
            if ago < DELAY + 0.045: r["lead"] = min(0.10, r["lead"] + 0.02)
            elif ago > DELAY + SAFE - 0.03: r["lead"] = max(-0.12, r["lead"] - (ago - DELAY - SAFE) - 0.04)   # he connected after the roll wore off
        self.log.append(dict(t=round(now, 2), event="hit", anim=a, at=round(t, 2), lost=lost, rolled=bool(self.roll and now - self.roll[0] < 1.0)))

    def step(self, now, s):
        """s: hp maxhp sp maxsp bhp bmax dist anim t len   ->  (buttons, (lx, ly))"""
        if s["anim"] in FLICKER and self.key: s = dict(s, anim=self.key[0], t=now - self.key[1])
        if self.last_hp is not None and s["hp"] < self.last_hp: self.took_damage(now, s, self.last_hp - s["hp"])
        if self.drank and now - self.drank[0] > DRINK:
            self.dry = 0 if s["hp"] > self.drank[1] + 40 else self.dry + (not self.drank[2])
            self.flasks = self.dry < 3; self.drank = None             # one press can get lost; three in a row means empty
        elif self.drank and self.last_hp is not None and s["hp"] < self.last_hp:
            self.drank = (self.drank[0], self.drank[1], True)   # hit while drinking: no verdict on the flask
        self.last_hp = s["hp"]
        key = (s["anim"], round(now - s["t"], 1))
        if self.key is None or key[0] != self.key[0] or abs(key[1] - self.key[1]) > 0.25:
            if self.key and 0.1 < key[1] - self.key[1] < 12:          # how long did the last one run, and how soon can this one hit?
                n = self.windows(key[0]); r = self.learned.of(self.model, self.key[0]).setdefault("runs", [])
                r.append([round(key[1] - self.key[1], 2), round(n[0][0], 2) if n else 1.0]); del r[:-20]
            self.key = key; self.rolled = {}
        if self.hold and now < self.hold[3]: return self.hold[1] if now < self.hold[0] else 0, self.hold[2]
        self.hold = None

        a, t, dist = s["anim"], s["t"], s["dist"]
        heal_at, keep, combo, risk = PLANS[self.plan]
        w = self.windows(a)
        cast = bool(w) and str(a) not in HITS.get(self.model, {})     # only known to hurt by experience: magic
        mine = s.get("mine", 0); down = 5000 <= mine < 6000            # knocked about: the game ignores everything for a while
        stunned = down and s.get("mine_t", 9) < UP.get(mine // 10, 1.0) - 0.05
        if down and not stunned and mine // 10 in (530, 550, 590, 591) and now >= self.busy:      # flat on the ground: roll up, much faster than standing up
            self.combo = 0; return self.press(now, CIRCLE, ROLL + 0.15, DIRS["back"], ms=0.03, stick_ms=0.22)

        r = self.learned.d.get(f"{self.model}/{a}")
        spare = LEAD - DELAY + (r["lead"] if r else 0)
        ahead = [x for x in w if x[1] > t and x[0] not in self.rolled]
        tth = ahead[0][0] - t if ahead else 99.0
        if self.later and self.later > now: tth = min(tth, self.later - now)
        hp, sp = s["hp"] / max(1, s["maxhp"]), s["sp"] / max(1, s["maxsp"])

        # 1. a hit is about to land: roll
        name = f"{self.model}/{a}"
        if name in HUG:
            w = ahead = []; tth = 99.0
            if HUG[name][0] < t < HUG[name][1] and dist > 2.0 and not stunned and now >= self.busy:      # caught in the beam: out sideways, then back in
                self.combo = 0; return self.press(now, CIRCLE, ROLL, (225, 45), ms=0.03, stick_ms=0.22)
        if name in DELAYED: self.later = now - t + DELAYED[name]
        if self.later and now + DELAY >= self.later - 0.10 and now >= self.busy and not stunned:
            if now < self.later: self.fell = self.later; self.later = None; self.combo = 0; return self.press(now, CIRCLE, ROLL, DIRS["left"], ms=0.03, stick_ms=0.22)
            self.fell = self.later; self.later = None
        if name in ANSWERS and ahead:
            due = next(((x, d) for x, d in ANSWERS[name] if x > t and x not in self.rolled), None)
            if due and t + DELAY >= due[0] and s["sp"] > 0 and now >= self.busy and not stunned:
                self.rolled[due[0]] = 1
                for x in ahead: self.rolled[x[0]] = 1
                self.roll = (now, a, due[1]); self.learned.of(self.model, a)["dirs"].setdefault(due[1], [0, 0])[0] += 1; self.combo = 0; self.fled = True
                return self.press(now, CIRCLE, ROLL, DIRS[due[1]], ms=0.03, stick_ms=0.22)
        rolls = None                        # stays None: too fast for rolls alone, so roll out of reach
        if ahead: rolls = cover(ahead, t + DELAY - 0.01, spare)
        if ahead and rolls is None: rolls = cover(ahead, t + DELAY - 0.01, 0.03, 0.08, 0.01)
        if ahead and name not in ANSWERS and dist < THREAT and t + DELAY >= (rolls[0] if rolls else ahead[0][0] - spare) and s["sp"] > 0 and now >= self.busy and not stunned:
            thirsty = hp < heal_at and self.flasks
            d = "forward" if cast else self.learned.pick(self.model, a) if rolls and not thirsty and name not in RETREAT else "back"; st = self.learned.of(self.model, a)["dirs"].setdefault(d, [0, 0]); st[0] += 1
            for x in ahead:
                if x is ahead[0] or min(x[1], x[0] + 0.30) <= t + DELAY + SAFE: self.rolled[x[0]] = 1
            self.roll = (now, a, d); self.combo = 0; self.fled = rolls is None and not cast
            return self.press(now, CIRCLE, ROLL, DIRS[d], ms=0.03, stick_ms=0.22)   # the game rolls when Circle is let go, with the stick still held
        if stunned: return 0, (128, 128)
        if t < RETREAT.get(f"{self.model}/{a}", 0):
            if now >= self.busy and hp < 0.92 and self.flasks and (dist > 5 or a == 20010 or t < 1.5) and (not ahead or tth > DRINK + LEAD and hp < 0.5 or a == 20005 and tth > DRINK + LEAD):
                self.drank = (now, s["hp"], False); self.combo = 0; return self.press(now, SQUARE, DRINK)
            return 0, (128, 255 if now >= self.busy and dist < 15 else 128)
        # quiet: how long until something can hit us
        recovering = bool(w) and not ahead
        quiet = tth if ahead else tth if self.later and self.later > now and tth < 2.5 else self.learned.quiet(self.model, a, t, w, risk)
        more = now >= self.swung + CHAIN and now < self.swung + SWING and quiet > 0.12 + SWING + LEAD + 0.04
        if now < self.busy and not more: return 0, (128, 128)
        # 2. drink
        if hp < heal_at and self.flasks and now >= self.busy and (quiet > DRINK + LEAD if ahead else quiet > SIP + (0.25 if len((r or {}).get("runs", [])) < 3 else 0) or (dist > 5.5 and not ahead)):
            self.drank = (now, s["hp"], False); self.combo = 0
            return self.press(now, SQUARE, DRINK)
        # 3. punish
        if dist < REACH and sp > keep and self.combo < combo and hp >= heal_at * 0.6 and quiet > SWING + LEAD:
            if abs(s.get("off", 0.0)) > 0.5: return 0, (128, 0)       # turn to face it first
            self.combo += 1; self.swung = now
            return self.press(now, R1, SWING + (0.12 if more else 0))
        if not recovering: self.combo = 0
        # 4. move: back off to drink, otherwise stay close (roll-punish range) and circle
        if hp < heal_at and self.flasks: return 0, (128, 255)
        if ahead and self.fled and self.rolled and not cast: return 0, (128, 255)    # stay out until the combo is over
        if dist > (1.3 if name in HUG else REACH - 0.4): return 0, (100, 0)
        return 0, (0, 128)


def secret(name):
    if os.environ.get(name): return os.environ[name]
    if os.path.exists(ENV):
        for l in open(ENV):
            if m := re.match(rf"\s*(?:export )?{name}=(.+)", l): return m[1].strip().strip("\"'")
    raise SystemExit(f"{name} is missing: put it in .env, or run with --no-ai")


class Strategist(threading.Thread):
    """GPT-6 Luna picks the plan every few seconds. Slow or offline: the last plan stands."""
    SCHEMA = {"type": "json_schema", "name": "plan", "strict": True, "schema": {"type": "object", "additionalProperties": False,
              "required": ["plan"], "properties": {"plan": {"type": "string", "enum": list(PLANS)}}}}

    def __init__(self, fighter):
        super().__init__(daemon=True); self.f = fighter; self.state = None; self.stop = False; self.calls = self.fails = 0
        self.key = secret(KEY)

    def ask(self, facts):
        body = {"model": MODEL, "reasoning": {"effort": "none"}, "service_tier": "priority", "max_output_tokens": 100, "text": {"format": self.SCHEMA},
                "instructions": "You set the plan for a Dark Souls III boss fight; a reflex system does the dodging. aggressive: long combos, heals late. "
                                "balanced: medium combos. safe: short combos in sure openings, heals early. Safe drags the fight out and costs flasks: use it only below 40% health or after two hits taken in the last 15 seconds. "
                                "Aggressive when above 70% health with no recent hits, or when the boss is nearly dead. Balanced otherwise.", "input": json.dumps(facts)}
        q = urllib.request.Request("https://api.openai.com/v1/responses", json.dumps(body).encode(),
                                   {"Authorization": "Bearer " + self.key, "Content-Type": "application/json"})
        d = json.load(urllib.request.urlopen(q, timeout=6))
        return json.loads(next(c["text"] for o in d["output"] if o["type"] == "message" for c in o["content"]))["plan"]

    def run(self):
        while not self.stop:
            s = self.state
            if s:
                hits = [e for e in self.f.log if e["event"] == "hit"][-5:]
                try:
                    p = self.ask({"player_hp": round(s["hp"] / s["maxhp"], 2), "boss_hp": round(s["bhp"] / max(1, s["bmax"]), 2), "flasks_left": self.f.flasks,
                                  "current_plan": self.f.plan, "recent_hits_taken": [{"seconds_ago": round(s["now"] - h["t"]), "hp_lost": h["lost"]} for h in hits]})
                    self.calls += 1
                    if p != self.f.plan: self.f.log.append(dict(t=round(s["now"], 2), event="plan", plan=p)); self.f.plan = p
                except Exception: self.fails += 1
            time.sleep(2.5)


# ---------- console ----------
class Agent:
    def __init__(self):
        self.s = socket.create_connection((HOST, 9113), 4); self.s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1); self.s.settimeout(15); self.pid = 0

    def _get(self, n):
        b = b""
        while len(b) < n:
            x = self.s.recv(n - len(b))
            if not x: raise ConnectionError("agent closed the connection")
            b += x
        return b

    def op(self, c, p=b""):
        self.s.sendall(c + struct.pack("<I", len(p)) + p); st, n = struct.unpack("<iI", self._get(8)); return st, self._get(n)

    def text(self, t): return self.op(b"T", t.encode())[1].decode("utf-8", "replace").strip()

    def read(self, a, n):
        out = b""
        while n:
            k = min(n, 1 << 20); st, d = self.op(b"R", struct.pack("<iQI", self.pid, a, k))
            if st: return None
            out += d; a += k; n -= k
        return out

    def chains(self, cs):
        p = struct.pack("<iH", self.pid, len(cs)) + b"".join(struct.pack("<QBH", b, len(o), n) + struct.pack(f"<{len(o)}i", *o) for b, o, n in cs)
        st, d = self.op(b"C", p)
        if st: raise OSError(f"chain read failed ({st})")
        q, out = 8, []
        for _, _, n in cs: out.append(d[q + 1:q + 1 + n] if d[q] else None); q += 1 + n
        return out

    def fast(self, cs, pad=None):
        """chains(), with an optional pad state (buttons, (lx, ly)), over datagrams: resent after 20 ms, given up after 300."""
        if not hasattr(self, "u"):
            self.u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); self.u.connect((HOST, 9113)); self.seq = -1; self.resent = 0
        self.seq += 1
        c = struct.pack("<iH", self.pid, len(cs)) + b"".join(struct.pack("<QBH", b, len(o), n) + struct.pack(f"<{len(o)}i", *o) for b, o, n in cs)
        m = struct.pack("<I", self.seq) + (b"C" + c if pad is None else b"B" + struct.pack("<I6B", pad[0], *pad[1], 128, 128, 0, 0) + c)
        end = time.time() + 0.3; self.u.settimeout(0.02); self.u.send(m)
        while time.time() < end:
            try: d = self.u.recv(2048)
            except (TimeoutError, ConnectionError): self.u.send(m); self.resent += 1; continue
            if len(d) >= 16 and struct.unpack_from("<I", d)[0] == self.seq:
                if struct.unpack_from("<i", d, 4)[0]: return None
                q, out = 16, []
                for _, _, n in cs: out.append(d[q + 1:q + 1 + n] if d[q] else None); q += 1 + n
                return out
        return None

    def pad(self, buttons=0, l=(128, 128), r=(128, 128)): return self.op(b"P", struct.pack("<I6B", buttons, *l, *r, 0, 0))[0]


# ---------- simulation ----------
def simulate(seed, dodge=True, model="c0001", noise=0.012, lag=0.06, cap=400):
    """A rough stand-in: the real boss's attack timings, a roll with 0.40 s of safety, and input delay."""
    R = random.Random(seed); f = Fighter(model, Learned()); atk = [k for k in HITS[model] if 3000 <= int(k) < 4000 and HITS[model][k][0][0] > 0.15]   # the rest only follow another attack
    hp, sp, bhp, dist, now = 1000.0, 100.0, 5000.0, 6.0, 0.0
    anim, start, length, done = 0, 0.0, 0.8, set(); q = []; act_until = 0; safe = (0, 0); prev = 0; sip = 0
    while hp > 0 and bhp > 0 and now < cap:
        now += 1 / 60; t = now - start
        if t > length:
            if anim or dist > 5: anim, length = 0, R.uniform(0.2, 0.9)
            else: anim = int(R.choice(atk)); length = HITS[model][str(anim)][-1][1] + R.uniform(0.35, 1.3)   # the real one paused 0.3 to 1.3 s
            start, done, t = now, set(), 0.0
        for i, (a, b) in enumerate(HITS[model].get(str(anim), [])):
            if a <= t <= b and i not in done and dist < 4.5 and not safe[0] <= now <= safe[1]: done.add(i); hp -= 220; sip = 0
        b, st = f.step(now, dict(hp=max(0, hp), maxhp=1000, sp=sp, maxsp=100, bhp=bhp, bmax=5000, dist=dist, anim=anim, t=max(0, t + R.gauss(0, noise)), len=length))
        q.append((now + lag, b, st))
        while q and q[0][0] <= now:
            _, b, st = q.pop(0); new = (b & ~prev & ~CIRCLE) | (prev & ~b & CIRCLE); prev = b
            if now >= act_until:
                if new & CIRCLE and sp > 0 and dodge and st != (128, 128): safe = (now + 0.02, now + 0.45); act_until = now + 0.7; sp -= 16; dist = min(12, max(1.5, dist + (st[1] - 128) / 128 * 3.5))
                elif new & R1 and sp > 0:
                    act_until = now + 0.78; sp -= 20
                    if dist < REACH + 0.5: bhp -= 110
                elif new & SQUARE: act_until = now + 1.7; sip = now + 0.95
                else: dist = max(1.5, min(12, dist + (st[1] - 128) / 128 * 4 / 60))
        if sip and now >= sip: hp = min(1000, hp + 400) if hp > 0 else hp; sip = 0
        if now >= act_until: sp = min(100, sp + 45 / 60)
    return bhp <= 0, now, len([e for e in f.log if e["event"] == "hit"])


def _sim(a): return simulate(a[0], **a[1])


def sim():
    from concurrent.futures import ProcessPoolExecutor
    r = cover([[0.633, 0.767], [1.2, 1.3]], 0.1)              # second hit 0.57 s later: only an early first roll works
    assert r and len(r) == 2 and r[1] - r[0] >= ROLL - 1e-9 and r[1] < 1.2, r
    assert cover([[0.467, 0.6], [0.867, 1.0], [1.267, 1.4]], 0.1) is None
    N = 60
    with ProcessPoolExecutor(6) as p: on, off = [list(p.map(_sim, [(i, dict(dodge=d)) for i in range(N)])) for d in (True, False)]
    for n, r in (("with dodging", on), ("rolls disabled", off)):
        print(f"{n}: won {sum(x[0] for x in r)}/{N}, mean {sum(x[1] for x in r) / N:.0f} s, hits taken {sum(x[2] for x in r) / N:.1f}")
    assert sum(x[0] for x in on) > sum(x[0] for x in off), "dodging must help"


if __name__ == "__main__":
    if sys.argv[1:2] == ["sim"]: sim()
    else: import live; live.main(sys.argv[1:])
