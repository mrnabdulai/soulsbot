"""Rebuild how long each of his moves lasts, and how soon a hit follows, from recorded fights: python3 learn.py fight-2.csv ..."""
import bot, csv, json, sys

def moves(path):
    out = []; p = None
    for r in csv.DictReader(open(path)):
        t, a, at = float(r["t"]), int(r["anim"]), float(r["at"])
        if a in bot.FLICKER: continue
        if p is None or a != p[1] or abs((t - at) - p[0]) > 0.25: out.append([t - at, a]); p = out[-1]
    return [x for i, x in enumerate(out) if i + 1 == len(out) or out[i + 1][0] - x[0] > 0.1]

def hits(path):
    """(animation, time in it, safe until) for every real hit we took, leaving out network freezes."""
    p = main = rolled = None
    for r in csv.DictReader(open(path)):
        t = float(r["t"]); a = int(r["anim"]); at = float(r["at"]); b = int(r["buttons"], 16)
        if a in bot.FLICKER and main: a = main[0]; at = t - main[1]
        else: main = (a, t - at)
        if p and b & bot.CIRCLE and not p[1] & bot.CIRCLE: rolled = t
        if p and p[0] - float(r["hp"]) >= 100 and float(r["gap"]) < 0.15:
            yield a, at, at - (t - rolled) + bot.DELAY + bot.SAFE if rolled is not None and t - rolled < 1 else None
        p = (float(r["hp"]), b)

if __name__ == "__main__":
    L = bot.Learned(bot.LEARN); f = bot.Fighter("c5280", L)
    for v in L.d.values(): v["runs"] = []; v["contacts"] = []
    for path in sys.argv[1:]:
        for a, at, safe in hits(path): L.contact("c5280", a, f.windows(a, False), at, safe)
    for path in sys.argv[1:]:
        m = moves(path)
        for (t0, a), (t1, b) in zip(m, m[1:]):
            if t1 - t0 < 12: w = f.windows(b); L.of("c5280", a).setdefault("runs", []).append([round(t1 - t0, 2), round(w[0][0], 2) if w else 1.0])
    L.save(); print(len(L.d), "moves known; contacts", {k[6:]: v["contacts"] for k, v in L.d.items() if v.get("contacts")})
