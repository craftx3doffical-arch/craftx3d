"""Read a 3D print file: its size, volume and surface, and, for a sliced file, the
slicer's own filament grams and print time. Plain Python, no extra packages.

    read(name, data) -> dict(kind, triangles, size=(x, y, z) mm, volume (mm³), area (mm²),
                             closed (True / False / None), sliced=None or {grams, seconds, metres, slicer})

Raises Unreadable with a sentence for the person when the file can't be used.
"""
import io
import math
import re
import struct
import zipfile
from xml.etree import ElementTree as ET

MAX_BYTES = 40 * 1024 * 1024           # biggest upload
MAX_UNZIPPED = 250 * 1024 * 1024       # what a 3MF may unpack to, against zip bombs
MAX_TRIANGLES = 2_500_000
CHECK_CLOSED_UP_TO = 100_000           # checking every edge costs memory (about 50 MB here), so bigger models skip it
KINDS = {'stl': 'STL model', '3mf': '3MF project', 'obj': 'OBJ model', 'gcode': 'Sliced G-code'}
UNITS = {'micron': 0.001, 'millimeter': 1.0, 'centimeter': 10.0, 'inch': 25.4, 'foot': 304.8, 'meter': 1000.0}


class Unreadable(ValueError):
    pass


def kind_of(name):
    ext = (name or '').rsplit('.', 1)[-1].lower()
    return {'gco': 'gcode', 'g': 'gcode'}.get(ext, ext) if ext in ('stl', '3mf', 'obj', 'gcode', 'gco', 'g') else ''


# ── Geometry ─────────────────────────────────────────────────────────────────
class _Mesh:
    """Adds triangles one by one, keeping only running totals (so memory stays small)."""

    def __init__(self, check_edges=True, keep=0):
        self.n = 0
        # For pictures: corners snapped to a grid that grows coarser as needed, so a big model
        # becomes a smaller one with the same shape and no holes.
        self.keep, self.cell, self.kept = keep, 0.05, {}
        self.vol = self.area = 0.0
        self.lo = [math.inf] * 3
        self.hi = [-math.inf] * 3
        self.edges = {} if check_edges else None

    def add(self, a, b, c):
        self.n += 1
        if self.n > MAX_TRIANGLES:
            raise Unreadable(f'This model has more than {MAX_TRIANGLES:,} triangles. Reduce it in your slicer or 3D program and upload again.')
        ax, ay, az = a
        bx, by, bz = b
        cx, cy, cz = c
        self.vol += ax * (by * cz - bz * cy) - ay * (bx * cz - bz * cx) + az * (bx * cy - by * cx)
        ux, uy, uz, vx, vy, vz = bx - ax, by - ay, bz - az, cx - ax, cy - ay, cz - az
        tri = math.sqrt((uy * vz - uz * vy) ** 2 + (uz * vx - ux * vz) ** 2 + (ux * vy - uy * vx) ** 2) / 2
        self.area += tri
        lo, hi = self.lo, self.hi
        for p in (a, b, c):
            for i in (0, 1, 2):
                if p[i] < lo[i]:
                    lo[i] = p[i]
                if p[i] > hi[i]:
                    hi[i] = p[i]
        if self.keep:
            q = 1 / self.cell
            t = tuple((round(p[0] * q), round(p[1] * q), round(p[2] * q)) for p in (a, b, c))
            if t[0] != t[1] and t[1] != t[2] and t[0] != t[2]:
                self.kept[tuple(sorted(t))] = t          # the same face twice is kept once, facing its first way
                if len(self.kept) > self.keep:
                    self._coarser()
        e = self.edges
        if e is not None and tri > 1e-9:          # a zero-size sliver has no real edges
            if self.n > CHECK_CLOSED_UP_TO:
                self.edges = None
                return
            ka, kb, kc = (tuple(round(v, 4) for v in p) for p in (a, b, c))
            for k in ((ka, kb) if ka < kb else (kb, ka), (kb, kc) if kb < kc else (kc, kb), (kc, ka) if kc < ka else (ka, kc)):
                e[k] = e.get(k, 0) + 1

    def _coarser(self):
        while len(self.kept) > self.keep:
            self.cell *= 2
            again = {}
            for t in self.kept.values():
                n = tuple(tuple(round(v / 2) for v in p) for p in t)
                if n[0] != n[1] and n[1] != n[2] and n[0] != n[2]:
                    again.setdefault(tuple(sorted(n)), n)
            self.kept = again

    def triangles(self):
        c = self.cell
        return [tuple(tuple(v * c for v in p) for p in t) for t in self.kept.values()]

    def result(self, kind, scale=1.0):
        if not self.n or self.lo[0] == math.inf:
            raise Unreadable('No 3D shape was found in this file.')
        closed = None if self.edges is None else all(v == 2 for v in self.edges.values())
        size = tuple(round((self.hi[i] - self.lo[i]) * scale, 2) for i in range(3))
        if max(size) <= 0 or abs(self.vol) / 6 * scale ** 3 < 0.001:
            raise Unreadable('This model is flat or has no inside, so there is nothing to print. Export it again as a solid.')
        return {'kind': kind, 'triangles': self.n, 'size': size, 'volume': abs(self.vol) / 6 * scale ** 3,
                'area': self.area * scale ** 2, 'closed': closed, 'sliced': None, 'tris': self.triangles()}


def _stl(data, keep=0):
    if len(data) >= 84:
        n = struct.unpack_from('<I', data, 80)[0]
        if 84 + 50 * n == len(data):
            m = _Mesh(keep=keep)
            for t in struct.iter_unpack('<12fH', memoryview(data)[84:84 + 50 * n]):
                m.add(t[3:6], t[6:9], t[9:12])
            return m.result('stl')
    text = data[:200].lstrip().lower()
    if not text.startswith(b'solid'):
        raise Unreadable('This STL file is damaged or is not an STL file.')
    m = _Mesh(keep=keep)
    pts = []
    for line in io.TextIOWrapper(io.BytesIO(data), encoding='ascii', errors='replace'):
        line = line.strip()
        if line.startswith('vertex'):
            try:
                pts.append(tuple(float(v) for v in line.split()[1:4]))
            except ValueError:
                raise Unreadable('This STL file has a broken line, so it cannot be measured.')
            if len(pts) == 3:
                m.add(*pts)
                pts = []
    return m.result('stl')


def _obj(data, keep=0):
    verts, m = [], _Mesh(keep=keep)
    for line in io.TextIOWrapper(io.BytesIO(data), encoding='utf-8', errors='replace'):
        if line.startswith('v '):
            try:
                verts.append(tuple(float(v) for v in line.split()[1:4]))
            except ValueError:
                raise Unreadable('This OBJ file has a broken point, so it cannot be measured.')
        elif line.startswith('f '):
            try:
                ids = [int(p.split('/')[0]) for p in line.split()[1:]]
                pts = [verts[i - 1 if i > 0 else len(verts) + i] for i in ids]
            except (ValueError, IndexError):
                raise Unreadable('This OBJ file has a face that points to a missing corner.')
            for i in range(1, len(pts) - 1):
                m.add(pts[0], pts[i], pts[i + 1])
    return m.result('obj')


def _tag(el):
    return el.tag.rsplit('}', 1)[-1]


def _matrix(text):
    try:
        v = [float(x) for x in (text or '').split()]
    except ValueError:
        v = []
    return v if len(v) == 12 else None


def _times(a, b):
    """Transform a, then b (3MF row-vector 3×4 matrices)."""
    if a is None:
        return b
    if b is None:
        return a
    out = []
    for r in range(4):
        row = a[r * 3:r * 3 + 3]
        for c in range(3):
            out.append(sum(row[k] * b[k * 3 + c] for k in range(3)) + (b[9 + c] if r == 3 else 0))
    return out


def _apply(p, t):
    if t is None:
        return p
    x, y, z = p
    return (x * t[0] + y * t[3] + z * t[6] + t[9], x * t[1] + y * t[4] + z * t[7] + t[10], x * t[2] + y * t[5] + z * t[8] + t[11])


def _3mf(data, keep=0):
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        infos = z.infolist()
    except zipfile.BadZipFile:
        raise Unreadable('This 3MF file is damaged. Save it again from your slicer.')
    if sum(i.file_size for i in infos) > MAX_UNZIPPED:
        raise Unreadable('This 3MF file is too big once opened.')
    names = {i.filename.lstrip('/'): i.filename for i in infos}
    sliced = _3mf_sliced(z, names)

    files, scale = {}, 1.0

    def load(path):
        path = path.lstrip('/')
        if path not in files:
            if path not in names:
                raise Unreadable('This 3MF file points to a part that is missing.')
            objs, build = {}, []
            root = ET.fromstring(z.read(names[path]))
            for obj in root.iter():
                if _tag(obj) != 'object':
                    continue
                verts, tris, comps = [], [], []
                for el in obj.iter():
                    t = _tag(el)
                    if t == 'vertex':
                        verts.append((float(el.get('x', 0)), float(el.get('y', 0)), float(el.get('z', 0))))
                    elif t == 'triangle':
                        tris.append((int(el.get('v1')), int(el.get('v2')), int(el.get('v3'))))
                    elif t == 'component':
                        comps.append((el.get('objectid'), _ns_get(el, 'path') or path, _matrix(el.get('transform'))))
                objs[obj.get('id')] = (verts, tris, comps)
            for el in root.iter():
                if _tag(el) == 'item':
                    build.append((el.get('objectid'), _ns_get(el, 'path') or path, _matrix(el.get('transform'))))
            files[path] = (root, objs, build)
        return files[path]

    main = next((p for p in names if p.lower() == '3d/3dmodel.model'), None) or next((p for p in names if p.lower().endswith('.model')), None)
    if not main:
        if sliced:
            return {'kind': '3mf', 'triangles': 0, 'size': None, 'volume': None, 'area': None, 'closed': None, 'sliced': sliced, 'tris': []}
        raise Unreadable('No 3D model was found inside this 3MF file.')
    try:
        root, _objs, build = load(main)
        scale = UNITS.get(root.get('unit', 'millimeter'), 1.0)
        m = _Mesh(keep=keep)

        def draw(oid, path, t, depth=0):
            if depth > 20:
                raise Unreadable('This 3MF file has parts that point to each other in a loop.')
            verts, tris, comps = load(path)[1].get(oid, ([], [], []))
            for a, b, c in tris:
                m.add(_apply(verts[a], t), _apply(verts[b], t), _apply(verts[c], t))
            for cid, cpath, ct in comps:
                draw(cid, cpath, _times(ct, t), depth + 1)
        for oid, path, t in build:
            draw(oid, path, t)
        result = m.result('3mf', scale)
    except (ET.ParseError, ValueError, TypeError, IndexError, KeyError) as e:
        if isinstance(e, Unreadable):
            raise
        raise Unreadable('This 3MF file is damaged. Save it again from your slicer.')
    result['sliced'] = sliced
    return result


def _ns_get(el, name):
    for k, v in el.attrib.items():
        if k == name or k.endswith('}' + name):
            return v
    return None


def _3mf_sliced(z, names):
    """Bambu Studio / Orca keep the slice result in Metadata/slice_info.config; some keep G-code too."""
    info = next((names[p] for p in names if p.lower().endswith('slice_info.config')), None)
    if info:
        try:
            root = ET.fromstring(z.read(info))
        except ET.ParseError:
            root = None
        grams = secs = 0.0
        found = False
        if root is not None:
            for plate in root.iter('plate'):
                meta = {m.get('key'): m.get('value') for m in plate.iter('metadata')}
                try:
                    g, s = float(meta.get('weight') or 0), float(meta.get('prediction') or 0)
                except ValueError:
                    continue
                if g or s:
                    found = True
                    grams, secs = grams + g, secs + s
        if found:
            return {'grams': round(grams, 2) or None, 'seconds': int(secs) or None, 'metres': None, 'slicer': 'Bambu Studio / Orca'}
    gcode = next((names[p] for p in names if p.lower().endswith('.gcode')), None)
    if gcode:
        with z.open(gcode) as f:
            return _gcode(_ends(f.read(MAX_UNZIPPED)))
    return None


# ── Sliced G-code ────────────────────────────────────────────────────────────
def _ends(data, n=400_000):
    return data if len(data) <= 2 * n else data[:n] + b'\n' + data[-n:]


def _duration(text):
    text = text.strip()
    if re.fullmatch(r'\d+(\.\d+)?', text):
        return int(float(text))
    secs = 0
    for num, unit in re.findall(r'(\d+(?:\.\d+)?)\s*([dhms])', text):
        secs += float(num) * {'d': 86400, 'h': 3600, 'm': 60, 's': 1}[unit]
    if not secs and re.fullmatch(r'\d+:\d{2}:\d{2}', text):
        h, mi, s = map(int, text.split(':'))
        secs = h * 3600 + mi * 60 + s
    return int(secs) or None


def _nums(text):
    return sum(float(x) for x in re.findall(r'\d+(?:\.\d+)?', text))


def _gcode(data):
    text = data.decode('utf-8', 'replace')
    grams = secs = metres = None
    slicer = ''
    for raw in text.splitlines():
        line = raw.strip().lstrip(';').strip()
        low = line.lower()
        if not raw.lstrip().startswith(';') or not low:
            continue
        if not slicer:
            for word, name in (('bambustudio', 'Bambu Studio'), ('bambu studio', 'Bambu Studio'), ('orcaslicer', 'OrcaSlicer'), ('prusaslicer', 'PrusaSlicer'),
                               ('superslicer', 'SuperSlicer'), ('cura', 'Cura'), ('simplify3d', 'Simplify3D'), ('ideamaker', 'ideaMaker')):
                if word in low and ('generated' in low or 'flavor' in low or low.startswith(word)):
                    slicer = name
                    break
        m = re.match(r'^([^=:]+?)\s*[=:]\s*(.*)$', line)
        if not m:
            continue
        k, val = m.group(1).lower(), m.group(2)
        if k in ('total filament weight [g]', 'total filament used [g]') or (k == 'filament used [g]' and grams is None):
            grams = _nums(val) or grams
        elif k in ('estimated printing time (normal mode)', 'estimated printing time', 'total estimated time', 'time', 'print.time') and val:
            secs = _duration(val) or secs
        elif k == 'model printing time' and val:
            m = re.search(r'total estimated time:\s*(.+)$', val, re.I)
            secs = _duration(m.group(1)) if m else (secs or _duration(val.split(';')[0]))
        elif k == 'filament used' and val.rstrip().endswith('m') and not val.rstrip().endswith('mm'):
            metres = _nums(val)
        elif k == 'filament used [mm]':
            metres = _nums(val) / 1000 or metres
    if not (grams or secs or metres):
        raise Unreadable('No filament weight or print time was found in this G-code. Slice again with your slicer\'s normal settings and upload the .gcode file it saves (not .bgcode).')
    return {'grams': round(grams, 2) if grams else None, 'seconds': secs, 'metres': round(metres, 3) if metres else None, 'slicer': slicer or 'Slicer'}


def read(name, data, keep=0):
    """keep: also return up to this many triangles in 'tris', evenly sampled, for drawing previews."""
    kind = kind_of(name)
    if not kind:
        raise Unreadable('Upload an STL, 3MF, OBJ or G-code file.')
    if len(data) > MAX_BYTES:
        raise Unreadable(f'This file is over {MAX_BYTES // 1024 // 1024} MB. Reduce the model, or upload the sliced G-code instead.')
    if not data:
        raise Unreadable('This file is empty.')
    if kind == 'stl':
        return _stl(data, keep)
    if kind == 'obj':
        return _obj(data, keep)
    if kind == '3mf':
        return _3mf(data, keep)
    return {'kind': 'gcode', 'triangles': 0, 'size': None, 'volume': None, 'area': None, 'closed': None, 'sliced': _gcode(_ends(data)), 'tris': []}


def grams_from_metres(metres, density, diameter=1.75):
    """Filament length to grams: π r² × length × density."""
    return metres * 1000 * math.pi * (diameter / 2) ** 2 / 1000 * density
