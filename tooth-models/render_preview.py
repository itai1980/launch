#!/usr/bin/env python3
"""Render PNG previews of the STL teeth (buccal, mesial and occlusal views)
with a small z-buffer software rasterizer (numpy only)."""
import sys, os
import numpy as np, trimesh
from PIL import Image, ImageDraw, ImageFont

LIGHT = np.array([0.35, 0.55, 0.75]); LIGHT /= np.linalg.norm(LIGHT)
FILL = np.array([-0.6, -0.2, 0.5]); FILL /= np.linalg.norm(FILL)
BASE = np.array([238, 230, 212], float)

def rot(axis, deg):
    t = np.radians(deg); c, s = np.cos(t), np.sin(t)
    if axis == 'x': return np.array([[1, 0, 0], [0, c, -s], [0, s, c]])
    if axis == 'y': return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])
    return np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])

# screen: x right, y up, z towards viewer
VIEWS = {'buccal': rot('x', -90) @ rot('z', 180),
         'mesial': rot('x', -90) @ rot('z', 90),
         'occlusal': np.eye(3)}

def shade_fn(n):
    """Lambert key + fill light with a soft specular highlight (enamel-like sheen)."""
    n = n / (np.linalg.norm(n, axis=-1, keepdims=True) + 1e-12)
    key = np.clip(n @ LIGHT, 0, 1)
    fill = np.clip(n @ FILL, 0, 1)
    half = LIGHT + np.array([0, 0, 1.0]); half /= np.linalg.norm(half)
    spec = np.clip(n @ half, 0, 1) ** 40
    return 0.16 + 0.62 * key + 0.18 * fill + 0.25 * spec

def raster(m, R, px_per_mm, W, H, cx, cy):
    v = m.vertices @ R.T
    vn = m.vertex_normals @ R.T
    tri = v[m.faces]; tn = vn[m.faces]
    n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    keep = n[:, 2] > 0
    tri, tn = tri[keep], tn[keep]
    P = np.empty_like(tri)
    P[..., 0] = (tri[..., 0] - cx) * px_per_mm + W / 2
    P[..., 1] = H / 2 - (tri[..., 1] - cy) * px_per_mm
    P[..., 2] = tri[..., 2]
    zbuf = np.full((H, W), -np.inf); img = np.full((H, W), -1.0)
    for t, nn in zip(P, tn):
        x0, x1 = int(max(np.floor(t[:, 0].min()), 0)), int(min(np.ceil(t[:, 0].max()), W - 1))
        y0, y1 = int(max(np.floor(t[:, 1].min()), 0)), int(min(np.ceil(t[:, 1].max()), H - 1))
        if x1 < x0 or y1 < y0: continue
        xs, ys = np.meshgrid(np.arange(x0, x1 + 1) + 0.5, np.arange(y0, y1 + 1) + 0.5)
        (ax, ay, az), (bx, by, bz), (qx, qy, qz) = t
        den = (by - qy) * (ax - qx) + (qx - bx) * (ay - qy)
        if abs(den) < 1e-12: continue
        w0 = ((by - qy) * (xs - qx) + (qx - bx) * (ys - qy)) / den
        w1 = ((qy - ay) * (xs - qx) + (ax - qx) * (ys - qy)) / den
        w2 = 1 - w0 - w1
        inside = (w0 >= -1e-6) & (w1 >= -1e-6) & (w2 >= -1e-6)
        if not inside.any(): continue
        z = w0 * az + w1 * bz + w2 * qz
        sub = zbuf[y0:y1 + 1, x0:x1 + 1]; subi = img[y0:y1 + 1, x0:x1 + 1]
        upd = inside & (z > sub)
        if not upd.any(): continue
        nrm = w0[upd, None] * nn[0] + w1[upd, None] * nn[1] + w2[upd, None] * nn[2]
        sub[upd] = z[upd]; subi[upd] = shade_fn(nrm)
    return img

def tile(m, view, cell=260, mm=None):
    mm = mm or (15.0 if view == 'occlusal' else 30.0)
    R = VIEWS[view]
    v = m.vertices @ R.T
    cx, cy = (v[:, 0].min() + v[:, 0].max()) / 2, (v[:, 1].min() + v[:, 1].max()) / 2
    ppm = cell / mm
    img = raster(m, R, ppm, cell, cell, cx, cy)
    out = np.full((cell, cell, 3), 255.0)
    msk = img >= 0
    out[msk] = np.clip(np.outer(np.minimum(img[msk], 1.15), BASE), 0, 255)
    return out.astype(np.uint8)

def sheet(entries, out, cell=260, title=None):
    """entries: list of (label, mesh). Rows: buccal / mesial / occlusal."""
    views = ['buccal', 'mesial', 'occlusal']
    top = 40 if title else 0
    W, H = cell * len(entries), cell * len(views) + 30 + top
    im = Image.new('RGB', (W, H), 'white')
    d = ImageDraw.Draw(im)
    try: font = ImageFont.truetype('DejaVuSans.ttf', 18); tfont = ImageFont.truetype('DejaVuSans-Bold.ttf', 22)
    except Exception: font = tfont = ImageFont.load_default()
    if title: d.text((10, 8), title, fill='black', font=tfont)
    for j, (label, m) in enumerate(entries):
        if len(m.faces) > 15000: m = m.simplify_quadric_decimation(face_count=15000)
        d.text((j * cell + cell // 2 - 12, top + 4), label, fill='black', font=font)
        for i, vname in enumerate(views):
            im.paste(Image.fromarray(tile(m, vname, cell)), (j * cell, top + 30 + i * cell))
    im.save(out); print(out)

if __name__ == '__main__':
    out, files = sys.argv[1], sorted(sys.argv[2:])
    sheet([(os.path.basename(f).split('_')[0], trimesh.load(f)) for f in files], out)
