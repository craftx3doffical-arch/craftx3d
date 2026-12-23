"""Draw simple shaded pictures of a 3D model with Pillow, so a person (and the AI) can see
what the object is. These are previews, not product photos."""
import io
import math

from PIL import Image, ImageDraw

# (turn around the upright axis, tilt down), in degrees
VIEWS = [('Front', 30, 20), ('Back', 210, 30)]
BASE = (205, 208, 214)
SIZE = 560


def _rotate(p, cy, sy, cp, sp):
    x, y, z = p
    x, y = x * cy - y * sy, x * sy + y * cy             # turn around Z (up)
    y, z = y * cp - z * sp, y * sp + z * cp             # tilt
    return x, y, z                                      # x right, z up, y away from the camera


def picture(tris, yaw, pitch, size=SIZE):
    if not tris:
        return None
    cy, sy, cp, sp = math.cos(math.radians(yaw)), math.sin(math.radians(yaw)), math.cos(math.radians(pitch)), math.sin(math.radians(pitch))
    xs = [v[0] for t in tris for v in t]
    ys = [v[1] for t in tris for v in t]
    zs = [v[2] for t in tris for v in t]
    mid = ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2, (min(zs) + max(zs)) / 2)
    # Smooth shading: each corner takes the average direction of the faces around it
    rot = {}
    normals = {}
    faces = []
    for t in tris:
        pts = []
        for v in t:
            if v not in rot:
                rot[v] = _rotate((v[0] - mid[0], v[1] - mid[1], v[2] - mid[2]), cy, sy, cp, sp)
            pts.append(v)
        a, b, c = (rot[v] for v in pts)
        ux, uy, uz, vx, vy, vz = b[0] - a[0], b[1] - a[1], b[2] - a[2], c[0] - a[0], c[1] - a[1], c[2] - a[2]
        n = (uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx)
        if n == (0, 0, 0):
            continue
        for v in pts:
            s0 = normals.get(v, (0.0, 0.0, 0.0))
            normals[v] = (s0[0] + n[0], s0[1] + n[1], s0[2] + n[2])
        faces.append(pts)
    flat = []
    for pts in faces:
        light = 0.0
        for v in pts:
            nx, ny, nz = normals[v]
            length = math.sqrt(nx * nx + ny * ny + nz * nz) or 1
            light += abs(-ny * 0.8 + nz * 0.45 + nx * 0.35) / length     # light from the camera, a little from above
        a, b, c = (rot[v] for v in pts)
        flat.append(((a[1] + b[1] + c[1]) / 3, a, b, c, min(1.0, light / 3)))
    if not flat:
        return None
    span = max(max(abs(p[0]), abs(p[2])) for f in flat for p in f[1:4]) or 1
    big = size * 2                                                      # drawn large, then shrunk for smooth edges
    k = big * 0.44 / span
    img = Image.new('RGB', (big, big), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    for _, a, b, c, light in sorted(flat, key=lambda f: -f[0]):        # far faces first
        shade = 0.3 + 0.7 * light
        col = tuple(int(ch * shade) for ch in BASE)
        draw.polygon([(big / 2 + p[0] * k, big / 2 - p[2] * k) for p in (a, b, c)], fill=col, outline=col)
    out = io.BytesIO()
    img.resize((size, size), Image.LANCZOS).save(out, 'JPEG', quality=86, optimize=True)
    return out.getvalue()


def previews(tris):
    """[(label, jpeg bytes)] for each view that could be drawn."""
    out = []
    for label, yaw, pitch in VIEWS:
        jpg = picture(tris, yaw, pitch)
        if jpg:
            out.append((label, jpg))
    return out
