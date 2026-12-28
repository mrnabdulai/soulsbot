"""Runs the live code against a fake console with a fake game in its memory."""
import os, socket, struct, sys, threading, time; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__)))); import bot, live
bot.HOST = "127.0.0.1"; bot.LEARN = "/dev/null.none"; bot.Learned.save = lambda s: None
M = {}
def w(a, b):
    for i, x in enumerate(b): M[a + i] = x
def get(a, n): return bytes(M[a + i] for i in range(n)) if a in M and a + n - 1 in M else None
B = 0x400000; w(B + live.SIGN[0], live.SIGN[1])
def char(c, hp, x, z, name=None):
    w(c, bytes(0x1A00)); w(c, struct.pack("<Q", B + 0x4000000)); w(c + live.MODS, struct.pack("<Q", c + 0x2000)); w(c + 0x2000, bytes(0x100))
    for o, k in ((live.ANIM, 0x3000), (live.DATA, 0x4000), (live.PHYS, 0x5000)): w(c + 0x2000 + o, struct.pack("<Q", c + k)); w(c + k, bytes(0x200))
    w(c + 0x40D8, struct.pack("<ii", hp, hp)); w(c + 0x40F0, struct.pack("<ii", 100, 100)); w(c + 0x5080, struct.pack("<3f", x, 0, z))
    if name: w(c + 0x6C, struct.pack("<ii", int(name[1:]), 7))
W, ME, BOSS, SET, ARR = 0x10000000, 0x11000000, 0x12000000, 0x13000000, 0x14000000
w(B + live.WORLD, struct.pack("<Q", W)); w(W, bytes(0x3200)); w(W + 0x80, struct.pack("<Q", ME)); w(W + 0xC0, struct.pack("<i", 1)); w(W + 0xC8, struct.pack("<Q", SET))
w(SET, bytes(0x100)); w(SET + 0x80, struct.pack("<iiQ", 3, 0, ARR)); w(ARR, bytes(0xE00)); w(ARR + 0x38, struct.pack("<Q", BOSS))
char(ME, 1000, 0, 0); char(BOSS, 900, 20, 15, "c0001")
pads = []; t0 = time.time(); CAM = 0.9; P = dict(t=t0, b=0, x=0.0, z=0.0, prompt=2, roll=None, dirs=[])
def play(bt, lx, ly):
    """The player: stick moves relative to an unknown camera, a roll starts when Circle is let go with the stick held,
    and a prompt swallows everything until Circle is pressed twice."""
    now = time.time(); dt = min(0.1, now - P["t"]); P["t"] = now; new, off = bt & ~P["b"], P["b"] & ~bt; P["b"] = bt; pads.append((now, bt))
    if P["prompt"]: P["prompt"] -= bool(new & bot.CIRCLE); return
    x, y = lx - 128, ly - 128; moving = x * x + y * y > 2500; h = CAM + live.math.atan2(x, -y); rolling = P["roll"] and now - P["roll"] < 0.6
    if off & bot.CIRCLE and moving: P["roll"] = now; P["dirs"].append(h)
    if moving and not rolling: P["x"] -= 4 * dt * live.math.sin(h); P["z"] -= 4 * dt * live.math.cos(h); w(ME + 0x5074, struct.pack("<f", h))
    w(ME + 0x5080, struct.pack("<3f", P["x"], 0, P["z"])); w(ME + 0x3020, struct.pack("<ifff", 27115 if rolling else 20110 if moving else 0, 0, 0.1, 1.0)); w(ME + 0x30C0, struct.pack("<ii", 1, 0))
    if new & bot.R1 and live.math.dist((P["x"], P["z"]), (20, 15)) < bot.REACH + 0.3: h = struct.unpack("<i", get(BOSS + 0x40D8, 4))[0]; w(BOSS + 0x40D8, struct.pack("<i", max(0, h - 150)))
def animate():
    t = time.time() - t0; k = int(t / 3) % 10; e = BOSS + 0x3020
    w(e + 16 * k, struct.pack("<ifff", 3000 if k % 2 else 0, 0, t % 3, 3.0)); w(BOSS + 0x30C0, struct.pack("<ii", (k + 1) % 10, k))
def chain(p):
    animate(); q = 6; o = bytes(8)
    for _ in range(struct.unpack_from("<H", p, 4)[0]):
        a, d, k = struct.unpack_from("<QBH", p, q); q += 11; ok = True
        for off in struct.unpack_from(f"<{d}i", p, q):
            v = get(a, 8); a = struct.unpack("<Q", v)[0] + off if v else 0; ok = ok and a > 0x10000
        q += 4 * d; v = get(a, k) if ok else None; o += bytes([v is not None]) + (v or bytes(k))
    return o
def udp(u):
    k = 0
    while True:
        d, who = u.recvfrom(2048); k += 1
        if k % 23 == 0: continue                                       # lost packets
        p = d[5:]
        if d[4:5] == b"B": play(*struct.unpack_from("<I2B", p)); p = p[10:]
        u.sendto(d[:4] + bytes(4) + chain(p), who)
def srv(l):
    c, _ = l.accept()
    def rx(n):
        b = b""
        while len(b) < n:
            x = c.recv(n - len(b))
            if not x: raise EOFError
            b += x
        return b
    try:
        while True:
            op, n = struct.unpack("<cI", rx(5)); p = rx(n); st, o = 0, b""
            if op == b"L": o = b"77 CUSA07439 eboot.bin\n"
            elif op == b"T": o = b"ok device=0x9" + p
            elif op == b"R": _, a, k = struct.unpack("<iQI", p); o = get(a, k) or bytes(M.get(a + i, 0) for i in range(k)) * (a in M); st = 0 if o else -1
            elif op == b"C": o = chain(p)
            c.sendall(struct.pack("<iI", st, len(o)) + o)
    except EOFError: pass
u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); u.bind(("127.0.0.1", 9113)); threading.Thread(target=udp, args=(u,), daemon=True).start()
l = socket.create_server(("127.0.0.1", 9113)); threading.Thread(target=srv, args=(l,), daemon=True).start()
a = live.connect(); live.attach(a); me, ch, foes = live.pick_boss(a)
assert me == ME and foes == [(900, BOSS)], (me, foes); assert live.model_of(a, BOSS) == "c0001"
assert live.fight(a, me, BOSS, "c0001", ai=False, evict=False, limit=40, dead_for=1) == "boss dead"
rolls = [(t - t0) % 3 for (t, b), (_, p) in zip(pads[1:], pads) if b & bot.CIRCLE and not p & bot.CIRCLE and int((t - t0) / 3) % 2][-6:]
hit = bot.HITS["c0001"]["3000"][0][0]; print("rolls at", [round(x, 2) for x in rolls], "hit starts at", hit, "| real rolls", len(P["dirs"]))
assert P["dirs"] and rolls and all(0.08 < hit - x < 0.24 for x in rolls); print("ok")
