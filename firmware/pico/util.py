import time
_TAB = []
for _i in range(256):
    _c = _i
    for _ in range(8):
        _c = (_c >> 1) ^ 0xA001 if (_c & 1) else (_c >> 1)
    _TAB.append(_c)
def crc16(data):
    c = 0xFFFF
    for b in data:
        c = (c >> 8) ^ _TAB[(c ^ b) & 0xFF]
    return c
def clamp(v, lo, hi):
    return lo if v < lo else (hi if v > hi else v)
def round10(v):
    return int((v + 5) // 10) * 10
def u16(v): return int(v).to_bytes(2, 'little')
def u32(v): return int(v).to_bytes(4, 'little')
def i16(b): return int.from_bytes(b, 'little') if len(b) >= 2 else 0
def i32(b): return int.from_bytes(b, 'little') if len(b) >= 4 else 0
def fmt_ts(ts):
    t = time.localtime(ts)
    return "%04d-%02d-%02d %02d:%02d" % (t[0], t[1], t[2], t[3], t[4])
def jn(v): return 'null' if v is None else str(v)
def jb(v): return 'true' if v else 'false'
