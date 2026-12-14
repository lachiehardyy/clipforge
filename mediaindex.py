"""Time -> byte maps for single-file recordings (YouTube's DASH audio and video files), read from the file's own index.

A WebM file carries a Cues element and a DASH MP4/M4A file a 'sidx' box: both list where in the file each few seconds
start. With that, a stretch of a recording can be fetched with a plain byte-range request (fast, in chunks) instead of
asking ffmpeg or yt-dlp to seek inside the remote file (which YouTube slows to a crawl: a 10-minute audio section took
5 minutes that way on a real replay, against a couple of seconds by byte range).

parse(read, size) -> Index or None
    read(a, b) returns bytes [a, b) of the file; size is the file size if known (None otherwise).
Index.init      bytes that must precede any piece (headers / track description)
Index.points    [(seconds, byte_offset)] in time order; a piece must start at one of these offsets
Index.span(t0, t1) -> (start_seconds, byte_start, byte_end)   (byte_end exclusive; None = to the end of the file)
"""
import bisect
import struct

HEAD = 256 * 1024


class Index:
    def __init__(self, init, points, size):
        self.init = init
        self.points = points
        self.size = size
        self._t = [p[0] for p in points]

    def span(self, t0, t1):
        i = max(0, bisect.bisect_right(self._t, t0) - 1)
        j = bisect.bisect_right(self._t, t1)
        end = self.points[j][1] if j < len(self.points) else self.size
        return self.points[i][0], self.points[i][1], end


class _Buf:
    """Reads the file through `read`, keeping what was read from the start of the file."""

    def __init__(self, read, size):
        self.read, self.size, self.data = read, size, b""

    def need(self, end, clamp=False):
        if clamp and self.size:
            end = min(end, self.size)
        if end > len(self.data):
            want = max(end, len(self.data) + HEAD)
            if self.size:
                want = min(want, self.size)
            self.data += self.read(len(self.data), want)
        if end > len(self.data):
            raise ValueError("file ended early")

    def at(self, a, b):
        self.need(b)
        return self.data[a:b]


def parse(read, size=None):
    b = _Buf(read, size)
    b.need(min(64, size or 64))
    if b.data[:4] == b"\x1a\x45\xdf\xa3":
        return _webm(b, read, size)
    if b.data[4:8] in (b"ftyp", b"styp"):
        return _mp4(b, read, size)
    return None


# ---------------------------------------------------------------- WebM / Matroska

def _vint(buf, pos, keep_marker):
    first = buf[pos]
    n = 1
    while n <= 8 and not first & (0x80 >> (n - 1)):
        n += 1
    if n > 8:
        raise ValueError("bad EBML number")
    v = first if keep_marker else first & (0xFF >> n)
    unknown = not keep_marker and v == (0xFF >> n)
    for k in range(1, n):
        v = (v << 8) | buf[pos + k]
        unknown = unknown and buf[pos + k] == 0xFF
    return v, n, unknown


def _el(b, pos):
    """-> (id, data_start, data_end or None for unknown size)"""
    b.need(pos + 12, clamp=True)
    eid, n1, _ = _vint(b.data, pos, True)
    sz, n2, unk = _vint(b.data, pos + n1, False)
    ds = pos + n1 + n2
    return eid, ds, (None if unk else ds + sz)


def _uint(raw):
    return int.from_bytes(raw, "big") if raw else 0


def _children(b, start, end):
    pos = start
    while pos < end:
        eid, ds, de = _el(b, pos)
        if de is None:
            return
        yield eid, ds, de
        pos = de


SEGMENT, SEEKHEAD, INFO, TRACKS, CUES, CLUSTER = 0x18538067, 0x114D9B74, 0x1549A966, 0x1654AE6B, 0x1C53BB6B, 0x1F43B675


def _webm(b, read, size):
    eid, ds, de = _el(b, 0)                      # EBML header
    pos = de
    eid, seg0, seg_end = _el(b, pos)
    if eid != SEGMENT:
        return None
    scale = 1_000_000                            # TimecodeScale default: 1 ms
    cues_pos, cues = None, None
    init_end, first_cluster = None, None
    pos = seg0
    while True:
        eid, ds, de = _el(b, pos)
        if eid == CLUSTER:
            first_cluster = pos
            break
        if de is None:
            return None
        if eid == SEEKHEAD:
            for sid, sds, sde in _children(b, ds, de):
                if sid == 0x4DBB:
                    target, p = None, None
                    for k, kds, kde in _children(b, sds, sde):
                        if k == 0x53AB:
                            target = _uint(b.at(kds, kde))
                        elif k == 0x53AC:
                            p = _uint(b.at(kds, kde))
                    if target == CUES and p is not None:
                        cues_pos = seg0 + p
        elif eid == INFO:
            for k, kds, kde in _children(b, ds, de):
                if k == 0x2AD7B1:
                    scale = _uint(b.at(kds, kde))
        elif eid == TRACKS:
            init_end = de
        elif eid == CUES:
            cues = (ds, de)
        pos = de
        if size and pos >= size:
            break
    if init_end is None or first_cluster is None:
        return None
    if cues is None and cues_pos is not None:      # Cues after the media: fetch just that element
        hdr = read(cues_pos, cues_pos + 12)
        eid, n1, _ = _vint(hdr, 0, True)
        sz, n2, _ = _vint(hdr, n1, False)
        if eid != CUES:
            return None
        body = read(cues_pos + n1 + n2, cues_pos + n1 + n2 + sz)
        cb = _Buf(lambda a, c: b"", len(body))
        cb.data = body
        cues_b, cues = cb, (0, len(body))
    elif cues is not None:
        cues_b = b
    else:
        return None
    points = []
    for cid, cds, cde in _children(cues_b, *cues):
        if cid != 0xBB:
            continue
        t, cp = None, None
        for k, kds, kde in _children(cues_b, cds, cde):
            if k == 0xB3:
                t = _uint(cues_b.at(kds, kde))
            elif k == 0xB7 and cp is None:
                for q, qds, qde in _children(cues_b, kds, kde):
                    if q == 0xF1:
                        cp = _uint(cues_b.at(qds, qde))
        if t is not None and cp is not None:
            points.append((t * scale / 1e9, seg0 + cp))
    points.sort()
    if not points:
        return None
    # header = everything up to the end of Tracks, then straight into clusters. The pieces are fed to ffmpeg as a pipe,
    # so it never follows the (now meaningless) SeekHead or Cues positions.
    return Index(b.at(0, init_end), points, size)


# ---------------------------------------------------------------- DASH MP4 / M4A ('sidx')

def _boxes(b, pos, end=None):
    while end is None or pos < end:
        try:
            b.need(pos + 16)
        except ValueError:
            return
        sz, typ = struct.unpack(">I4s", b.data[pos:pos + 8])
        hdr = 8
        if sz == 1:
            sz = struct.unpack(">Q", b.data[pos + 8:pos + 16])[0]
            hdr = 16
        if sz < hdr:
            return
        yield typ, pos, hdr, sz
        pos += sz


def _mp4(b, read, size):
    init_end = None
    for typ, pos, hdr, sz in _boxes(b, 0):
        if typ == b"moov":
            init_end = pos + sz
        elif typ == b"sidx":
            if init_end is None:
                return None
            d = b.at(pos + hdr, pos + sz)
            ver = d[0]
            timescale = struct.unpack(">I", d[8:12])[0]
            if ver == 0:
                ept, first_off = struct.unpack(">II", d[12:20])
                o = 20
            else:
                ept, first_off = struct.unpack(">QQ", d[12:28])
                o = 28
            count = struct.unpack(">H", d[o + 2:o + 4])[0]
            o += 4
            off = pos + sz + first_off
            t = ept
            points = []
            for _ in range(count):
                ref, dur, _sap = struct.unpack(">III", d[o:o + 12])
                o += 12
                if ref >> 31:          # points at another sidx: not used by DASH single-file media
                    return None
                points.append((t / timescale, off))
                off += ref & 0x7FFFFFFF
                t += dur
            return Index(b.at(0, init_end), points, size or off)
        elif typ in (b"moof", b"mdat"):
            return None
    return None
