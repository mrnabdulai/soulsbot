"""Live half of the bot: find the game, the player and the boss in memory, then run the fight."""
import bot, json, math, os, re, socket, struct, time

WORLD = 0x4AD0B90            # WorldChrMan pointer, CUSA07439 01.03, relative to the program's base
PLAYER, MODS = 0x80, 0x18C8  # PlayerIns in WorldChrMan; module table in every character
ANIM, DATA, PHYS = 0x10, 0x18, 0x68
SIGN = (0x4174B6C, b"WorldChrMan\0")
f4 = lambda b, o=0: struct.unpack_from("<f", b, o)[0]
i4 = lambda b, o=0: struct.unpack_from("<i", b, o)[0]
q8 = lambda b: struct.unpack(f"<{len(b) // 8}Q", b[:len(b) // 8 * 8])
heap = lambda p: 0x10000 < p < 0x800000000000 and p % 8 == 0


def connect():
    if not bot.HOST: raise SystemExit("set PS5_HOST to your console's address")
    try: return bot.Agent()
    except OSError: pass
    with socket.create_connection((bot.HOST, 9021), 5) as s: s.sendall(open(f"{bot.HERE}/agent/agent.elf", "rb").read())
    for _ in range(20):
        time.sleep(0.3)
        try: return bot.Agent()
        except OSError: pass
    raise SystemExit("agent did not start; is the ELF loader (port 9021) running?")


def attach(a):
    ps = a.op(b"L")[1].decode()
    a.pid = next((int(l.split()[0]) for l in ps.splitlines() if "CUSA07439" in l and "eboot" in l), 0)
    if not a.pid: raise SystemExit("Dark Souls III is not running")
    for lo in range(0, 0x100000000, 0x4000 * 400):   # the console loads it somewhere new every launch
        at = [lo + k * 0x4000 for k in range(400)]
        for b, v in zip(at, a.chains([(b + SIGN[0], (), len(SIGN[1])) for b in at])):
            if v == SIGN[1] and heap(q8(a.read(b + WORLD, 8) or bytes(8))[0]): a.base = b; return
    raise SystemExit("not in game yet, or not the version the bot knows (CUSA07439 01.03)")


def characters(a):
    """Every character in the active map blocks, read exactly the way the game lists them. Never follows a pointer
    of unknown type: doing that crashed the console once."""
    w = q8(a.read(a.base + WORLD, 8) or bytes(8))[0]
    if not heap(w): return {}, 0
    top = a.read(w + PLAYER, 0xC8) or bytes(0xC8); me = q8(top)[0]; n = i4(top, 0x40)
    if not heap(me) or not 0 <= n <= 16: return {}, 0
    found = [me]
    for block in q8(top[0x48:0x48 + 8 * n]):
        head = a.read(block + 0x80, 16) if heap(block) else None
        if not head: continue
        count, table = i4(head), q8(head)[1]
        if 0 < count <= 1024 and heap(table) and (t := a.read(table, count * 0x38)): found += [p for p in q8(t)[::7] if heap(p)]
    good = lambda v: v and a.base < q8(v)[0] < a.base + 0x5000000          # a real object of this program
    found = [p for p, v in zip(found, a.chains([(p, (), 8) for p in found])) if good(v)]
    out = {}
    for i in range(0, len(found), 100):
        part = found[i:i + 100]; r = a.chains([c for p in part for c in ((p + MODS, (DATA, 0xD8), 8), (p + MODS, (PHYS, 0x80), 12))])
        for k, p in enumerate(part):
            if not r[2 * k] or not r[2 * k + 1]: continue
            hp, mx = struct.unpack("<ii", r[2 * k]); out[p] = (hp, mx, struct.unpack("<3f", r[2 * k + 1]))
    return out, me


def model_of(a, c):
    b = a.read(c + 0x6C, 4); return f"c{i4(b):04d}" if b else None


def ring(b):
    """Newest entry of the animation ring: 10 x (id, time before the last step, time now, length), then the next free slot."""
    e = (i4(b, 0xA0) - 1) % 10
    return i4(b, 16 * e), f4(b, 16 * e + 8), f4(b, 16 * e + 12)


wrap = lambda x: (x + math.pi) % (2 * math.pi) - math.pi
heading = lambda dx, dz: math.atan2(-dx, -dz)          # the game's own facing angle for a direction


def snapshot(a, me, boss, pad=None):
    """One datagram each way: set the pad, read the fight."""
    r = a.fast([(me + MODS, (DATA, 0xD8), 0x20), (me + MODS, (PHYS, 0x70), 0x1C), (boss + MODS, (DATA, 0xD8), 8),
                (boss + MODS, (PHYS, 0x70), 0x1C), (boss + MODS, (ANIM, 0x20), 0xB0), (me + MODS, (ANIM, 0x20), 0xB0)], pad)
    if not r or None in r: return None
    p, q = struct.unpack_from("<3f", r[1], 0x10), struct.unpack_from("<3f", r[3], 0x10); an, t, ln = ring(r[4])
    to = heading(q[0] - p[0], q[2] - p[2])
    return dict(hp=i4(r[0]), maxhp=i4(r[0], 4), sp=i4(r[0], 0x18), maxsp=i4(r[0], 0x1C), bhp=i4(r[2]), bmax=i4(r[2], 4), dist=math.dist(p, q),
                anim=an, t=t, len=ln, me=p, to=to, off=wrap(to - f4(r[1], 4)), mine=ring(r[5])[0], mine_t=ring(r[5])[1])


class Steer:
    """Turns 'towards the boss' into a stick position. Learns the camera's angle from where the stick makes us go,
    so it works with or without lock-on."""
    def __init__(self): self.cam = None; self.past = []; self.locked = None

    def saw(self, now, s, stick):
        """stick: what was held during the last tick."""
        x, y = stick[0] - 128, stick[1] - 128
        th = math.atan2(x, -y) if x * x + y * y > 2500 else None
        walk = 20000 <= s["mine"] < 23000
        if self.locked and walk and abs(s["off"]) < 0.3: self.cam = s["to"]       # locked on: the camera looks at the boss
        self.past = [p for p in self.past if now - p[0] < 0.4] + [(now, s["me"], th, s["mine"], abs(s["off"]))]
        held = [p for p in self.past if now - p[0] <= 0.26]; old = [p for p in held if now - p[0] >= 0.10]
        if not old or now - held[0][0] < 0.2 or any(p[2] is None or not 20000 <= p[3] < 23000 for p in held): return
        if max(abs(wrap(p[2] - th)) for p in held) > 0.3: return
        dx, dz = s["me"][0] - old[-1][1][0], s["me"][2] - old[-1][1][2]
        if math.hypot(dx, dz) < 0.15: return
        c = wrap(heading(dx, dz) - sum(wrap(p[2] - th) for p in held) / len(held) - th)
        aside = abs(wrap(heading(dx, dz) - s["to"]))                  # walking sideways while facing him: locked on
        if aside > 0.8 and max(p[4] for p in held) < 0.3: self.locked = True
        if aside > 0.8 and min(p[4] for p in held) > 0.5: self.locked = False
        if self.locked and abs(s["off"]) < 0.3: return
        self.cam = c if self.cam is None else wrap(self.cam + 0.35 * wrap(c - self.cam))

    def stick(self, s, rel):
        """rel: a stick position as if the camera looked straight at the boss."""
        x, y = rel[0] - 128, rel[1] - 128; m = min(127, math.hypot(x, y))
        if m < 20 or self.cam is None: return rel
        th = s["to"] + math.atan2(x, -y) - self.cam
        return round(128 + m * math.sin(th)), round(128 - m * math.cos(th))


def pick_boss(a):
    ch, me = characters(a)
    if me not in ch: raise SystemExit("load your character first")
    kind = dict(zip(ch, a.chains([(k + 0x70, (), 4) for k in ch])))        # character type: 7 is a boss
    foes = sorted(((v[1], k) for k, v in ch.items() if v[0] > 0 and kind[k] and i4(kind[k]) == 7), reverse=True)
    return me, ch, foes


def real_pads(log, mine=0, seconds=2.5):
    """Controllers in the table the console logs when a pad arrives. The log must be open before the pad is."""
    data, end = b"", time.time() + seconds; log.settimeout(0.5)
    while time.time() < end:
        try: x = log.recv(65536)
        except TimeoutError: continue
        if not x: break
        data += x
        table = data.rpartition(b"[CIM]  Pad")[2]                       # the log replays old tables: ours names our pad
        if mine and b"%016x" % mine in table and table.count(b"[CIM] [") >= 4 and table.endswith(b"\n"): break
    log.close(); t = data.decode("utf-8", "replace").rsplit("[CIM]  Pad", 1)
    return [int(w, 16) for w in re.findall(r"\[CIM\] \[\d+\] (0x[0-9a-fA-F]+) 0x", t[1])] if len(t) == 2 else []


def main(args):
    a = connect(); print(a.text("ping")); attach(a)
    me, ch, foes = pick_boss(a)
    print(f"game pid {a.pid}, base {a.base:#x}; you {ch[me][0]}/{ch[me][1]} HP; {len(foes)} boss(es) loaded")
    for mx, k in foes[:5]: print(f"  {k:#x} {model_of(a, k)} {ch[k][0]}/{mx} HP, {math.dist(ch[k][2], ch[me][2]):.1f} m")
    if args[:1] != ["fight"] or not foes: return
    boss = foes[0][1]; model = model_of(a, boss)
    if model not in bot.HITS: raise SystemExit(f"no attack data for {model}: make hits.json with tools/extract_hits.py")
    if "--no-ai" not in args: bot.secret(bot.KEY)                      # better now than in the arena
    if "--wait-pad" in args:
        print("press PS on your controller", flush=True)
        if not wait_real(): raise SystemExit("no controller connected")
        me, ch, foes = pick_boss(a); boss = foes[0][1]
    fight(a, me, boss, model, "--no-ai" not in args)


def take_pad(a, evict):
    """Create the virtual pad next to the real one. Returns the real ones, to disconnect when the fight starts."""
    log = socket.create_connection((bot.HOST, 3232), 4) if evict else None
    ans = a.text("pad open"); print(ans)
    if not ans.startswith("ok"): raise SystemExit("the console refused the virtual pad")
    if not evict: return []
    mine = int(re.search(r"device=(0x[0-9a-f]+)", a.text("pad status"))[1], 16)
    real = [d for d in real_pads(log, mine) if d not in (mine, 0, 0xFFFFFFFFFFFFFFFF)]
    return real


def take_over(a, me, boss, steer, real, tries=14):
    """Disconnect the real pads and make sure ours moves the character: push the stick; if nothing happens,
    a prompt is in the way, and Circle closes it."""
    for d in real: a.text(f"pad evict {d:x}")
    def hold(sec, b=0, l=(128, 128)):
        end = time.time() + sec; s = None
        while time.time() < end:
            s = snapshot(a, me, boss, (b, l)) or s
            if s: steer.saw(time.time(), s, l)
            time.sleep(1 / 60)
        return s
    hold(0.3)
    for k in range(tries):
        p = hold(0.05); q = hold(0.4, 0, (128, 0))
        if p and q and math.dist(p["me"], q["me"]) > 0.4 and steer.cam is not None: print(f"in control after {k + 1} tries", flush=True); return True
        hold(0.08, bot.CIRCLE); hold(0.35)
    return False


def wait_real(limit=900):
    """Until the player's own controller connects (PS button), going by the console's log."""
    with socket.create_connection((bot.HOST, 3232), 4) as log:
        log.settimeout(1); t0 = time.time(); data = b""
        while time.time() - t0 < limit:
            try: x = log.recv(65536)
            except TimeoutError: continue
            if not x: break
            if time.time() - t0 < 2: continue                         # what the log replays is old
            data = (data + x)[-200000:]
            t = data.decode("utf-8", "replace").rsplit("[CIM]  Pad", 1)
            if len(t) == 2 and t[1].count("\n") > 4 and any(int(w, 16) not in (0, 0xFFFFFFFFFFFFFFFF) for w in re.findall(r"\[CIM\] \[\d+\] (0x[0-9a-fA-F]+) 0x", t[1])): time.sleep(2); return True
    return False


def fight(a, me, boss, model, ai=True, evict=True, limit=900, start=52, dead_for=12):
    f = bot.Fighter(model, bot.Learned(bot.LEARN)); st = None; s = None; n = 0; result = "stopped"; t0 = time.time(); steer = Steer(); path = []
    trace = open(f"{bot.HERE}/last-fight.csv", "w"); trace.write("t,hp,sp,bhp,dist,anim,at,len,mine,off,cam,buttons,lx,ly,lock,plan,gap\n")
    try:
        # no virtual pad yet: next to the real one it makes the console ask which controller to use
        print(f"ready: go through the fog, the bot takes over at {start} m", flush=True); wait = time.time(); fresh = time.time()
        while True:
            if time.time() - fresh > 1:                               # dying or warping reloads everything
                fresh = time.time()
                try: me, _, foes = pick_boss(a); boss = foes[0][1] if foes else boss
                except (SystemExit, OSError): time.sleep(0.5); continue
            s = snapshot(a, me, boss)
            if s and (not path or math.dist(path[-1], s["me"]) > 0.3): path.append(s["me"])
            if s and s["hp"] > 0 and s["bhp"] > 0 and s["dist"] < start: break
            if time.time() - wait > limit: result = "nobody came"; return result
            time.sleep(0.05)
        json.dump(path, open(f"{bot.HERE}/last-path.json", "w"))
        if not take_over(a, me, boss, steer, take_pad(a, evict)): result = "the buttons never reached the game"; return result
        if ai: st = bot.Strategist(f); st.start()
        t0 = last = time.time(); miss = 0; zero = None; b, l = 0, (128, 128); asked = 0.0
        while time.time() - t0 < limit:
            tick = time.time(); new = snapshot(a, me, boss, (b, l))
            if new is None:
                miss += 1
                if miss > 20: result = "lost sight of the boss"; break
                continue
            now = time.time(); gap = now - last; last = now; miss = 0; s = new; s["gap"] = gap; n += 1; steer.saw(now, s, l)
            if s["hp"] <= 0: f.step(now, s); result = "you died"; break
            if s["bhp"] <= 0:                                         # some bosses refill for a second phase
                zero = zero or now
                if now - zero > dead_for: result = "boss dead"; break
                b, l = 0, steer.stick(s, (128, 255)); time.sleep(1 / 60); continue
            zero = None
            if st: st.state = dict(s, now=now)
            b, rel = f.step(now, s); l = steer.stick(s, rel)
            # lock on once it is close; R3 is a toggle, so press it again only when our own walking shows we are not locked
            if not b and now >= f.busy and not f.hold and s["dist"] < 13 and not steer.locked and now - asked > (8 if steer.locked is None else 1.5):
                b = bot.R3; f.hold = (now + 0.06, b, rel, now + 0.06); asked = now; steer.locked = None
            trace.write(f"{now - t0:.3f},{s['hp']},{s['sp']},{s['bhp']},{s['dist']:.2f},{s['anim']},{s['t']:.3f},{s['len']:.2f},{s['mine']},{s['off']:.2f},{steer.cam:.2f},{b:x},{l[0]},{l[1]},{steer.locked},{f.plan},{gap:.3f}\n")
            time.sleep(max(0, 1 / 60 - (time.time() - tick)))
    finally:
        trace.close()
        try: a.fast([], (0, (128, 128))); print(a.text("pad close"))
        finally:
            f.learned.save()
            if st: st.stop = True
        dt = time.time() - t0
        print(f"{result} after {dt:.0f} s; {n / max(dt, .01):.0f} decisions/s; boss at {s['bhp'] if s else '?'}/{s['bmax'] if s else '?'} HP; hits taken "
              f"{sum(e['event'] == 'hit' for e in f.log)}" + (f"; {bot.NAME} {st.calls} answers, {st.fails} failures" if st else ""))
        for e in f.log: print("  ", e)
    return result


if __name__ == "__main__": main(__import__("sys").argv[1:])
