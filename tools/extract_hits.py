"""Make hits.json (when each attack can hurt you) from your own copy of Dark Souls III.

    python3 tools/extract_hits.py FOLDER     a folder holding the game's chr/c####.anibnd.dcx files, already unpacked

Every animation file lists its events; type 1 is an attack that is live from one moment to another."""
import json, os, re, struct, sys, zlib

def undcx(d):
    if d[:4] != b"DCX\0": return d
    i = d.find(b"DCA\0"); n = struct.unpack_from(">I", d, i + 4)[0]; assert b"DFLT" in d[:0x60], "unknown compression"
    return zlib.decompress(d[i + n:] if d[i + n] == 0x78 else d[i + 8:])

def bnd(d):
    """The files in a BND4 archive: (name, bytes)."""
    assert d[:4] == b"BND4"; n, = struct.unpack_from("<I", d, 0xC); first, = struct.unpack_from("<Q", d, 0x10); size, = struct.unpack_from("<Q", d, 0x20)
    for i in range(n):
        length, _, at, _, name = struct.unpack_from("<QQIiI", d, first + i * size + 8); end = name
        while d[end:end + 2] != b"\0\0": end += 2
        yield d[name:end].decode("utf-16-le"), d[at:at + length]

def tae(d):
    """{animation: [[start, end], ...]}"""
    if d[:4] != b"TAE ": return {}
    n, = struct.unpack_from("<i", d, 0x54); table, = struct.unpack_from("<q", d, 0x58); out = {}
    for i in range(n):
        anim, off = struct.unpack_from("<qq", d, table + 16 * i); events, _, _, _, count = struct.unpack_from("<qqqqi", d, off); w = []
        for k in range(count):
            s, e, p = struct.unpack_from("<qqq", d, events + 24 * k)
            if struct.unpack_from("<q", d, p)[0] == 1:
                x = [round(struct.unpack_from("<f", d, o)[0], 3) for o in (s, e)]
                if x not in w: w.append(x)
        if w: out[anim] = sorted(w)
    return out

def character(path):
    out = {}
    for name, x in bnd(undcx(open(path, "rb").read())):
        if not name.lower().endswith(".tae"): continue
        m = re.search(r"\\a(\d+)\.tae$", name.lower()); base = int(m[1]) * 1000000 if m else 0      # a03.tae holds animations 3000000 and up
        out.update({str(base + a): w for a, w in tae(x).items()})
    return out

if __name__ == "__main__":
    if len(sys.argv) != 2: raise SystemExit(__doc__)
    res = {}
    for root, _, files in os.walk(sys.argv[1]):
        for f in sorted(files):
            if m := re.match(r"(c[1-9]\d*)\.anibnd(\.dcx)?$", f):
                try: r = character(os.path.join(root, f))
                except Exception as e: print(m[1], "skipped:", repr(e)[:100]); continue
                if r: res[m[1]] = r
    if not res: raise SystemExit("no attack timings found: is this the folder with the c####.anibnd.dcx files?")
    out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hits.json")
    json.dump(res, open(out, "w"), separators=(",", ":")); print(len(res), "characters written to", out)
