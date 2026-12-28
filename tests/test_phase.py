"""The phase change, knockdowns and his recorded combos, checked against the decision logic."""
import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__)))); import bot
if "c5280" not in bot.HITS: raise SystemExit("skipped: needs hits.json, see tools/extract_hits.py")
def play(states, path=None):
    f = bot.Fighter("c5280", bot.Learned(path)); out = []; pb = 0
    for i, s in enumerate(states):
        b, l = f.step(i / 60, dict(dict(hp=700, maxhp=1000, sp=116, maxsp=116, bhp=300, bmax=6557, dist=2.0, len=8.0, off=0, mine=0, mine_t=0), **s)); out.append((i / 60, b & ~pb, l)); pb = b
    return out
def seen(o, bit): return [round(t, 2) for t, b, _ in o if b & bit]
o = play([dict(anim=20010, t=i / 60, hp=700 if i < 66 else 1000) for i in range(230)])
assert seen(o, bot.SQUARE) and not seen(o, bot.R1) and o[200][2][1] > 200, "kneeling: drink, then walk away, never swing"
o = play([dict(anim=20005, t=i / 60, dist=2 + i / 30, hp=1000) for i in range(260)]); assert not seen(o, bot.R1) and o[100][2][1] > 200, "blast coming: walk away"
o = play([dict(anim=2001, t=i / 60, mine=5302, mine_t=i / 60) for i in range(200)]); r = seen(o, bot.CIRCLE); assert r and 1.8 < r[0] < 2.0, r
o = play([dict(anim=2001, t=i / 60, mine=5102, mine_t=i / 60, hp=1000) for i in range(60)]); assert not [t for t, b, _ in o if b & (bot.R1 | bot.CIRCLE) and t < 0.75], "no presses while stunned"
o = play([dict(anim=1003023, t=i / 60, hp=500) for i in range(200)]); r = [(x, l) for x, b, l in o if b & bot.CIRCLE]
assert len(r) == 1 and 1.55 < r[0][0] < 1.62 and r[0][1][1] > 200 and not seen(o, bot.SQUARE), r     # one late roll backwards, no drinking in his wind-up
o = play([dict(anim=4003009, t=i / 60, dist=1.6, hp=1000, len=6.8) for i in range(300)]); assert not seen(o, bot.CIRCLE), "against him the beam is harmless"
o = play([dict(anim=4003009, t=i / 60, dist=4.0, hp=1000, len=6.8) for i in range(300)]); assert seen(o, bot.CIRCLE)[0] > 2.8 and o[60][2][1] < 50, "far from him: go in, roll out of the beam"
o = play([dict(anim=5003030, t=i / 60, dist=min(14, 3 + i / 20), hp=1000, len=9.0) for i in range(390)]); assert not seen(o, bot.R1) and all(l[1] > 200 for _, _, l in o[5:115]), "five-hit combo: run from the start"
o = play([dict(anim=5003024, t=i / 60, hp=1000, len=5.0) for i in range(300)] + [dict(anim=2001, t=i / 60, hp=1000) for i in range(90)]); r = [x for x in seen(o, bot.CIRCLE) if x > 5]; assert r and 5.7 < r[0] < 6.0, r
o = play([dict(anim=5003022, t=i / 60, hp=1000, len=3.3) for i in range(150)], bot.LEARN); r = seen(o, bot.CIRCLE); assert r and r[0] + 0.09 < 1.66 and r[0] + 0.52 > 1.82, r     # safe from 0.09 to 0.52 s after the press; he hits at 1.69 and 1.80
f = bot.Fighter("c5280", bot.Learned(bot.LEARN)); t = lambda a: bot.cover(f.windows(a), .1) or bot.cover(f.windows(a), .1, .03, .08, .01)
for a in (5003008, 3021, 2003010, 2003011): print(a, [[round(z, 2) for z in x] for x in f.windows(a)], "rolls at", t(a) and [round(x, 2) for x in t(a)])
print("ok")
