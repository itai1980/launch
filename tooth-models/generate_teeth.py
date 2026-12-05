#!/usr/bin/env python3
"""
Procedural generator of permanent human teeth (no third molars) for 3D printing.

Every tooth is described as a signed-distance field (crown body + cusps + ridges
- grooves/fossae, smoothly blended with anatomically placed roots), meshed with
marching cubes, cleaned and exported as STL in real-life millimetres.

Local tooth frame:  +x = mesial,  +y = buccal/labial,  +z = occlusal/incisal,
CEJ at z = 0, roots towards -z.  This handedness is the patient's upper-left /
lower-right side; quadrants 1 and 3 are produced by mirroring x.

Dimensions follow the classic Wheeler averages (mm).
Usage:  python3 generate_teeth.py [--voxel 0.12] [--faces 30000] [--out stl]
"""
import argparse, json, os
import numpy as np
import trimesh
from skimage.measure import marching_cubes

# ----------------------------------------------------------------- SDF helpers
def smin(a, b, k):
    h = np.clip(0.5 + 0.5 * (b - a) / k, 0.0, 1.0)
    return b * (1 - h) + a * h - k * h * (1 - h)

def smax(a, b, k):
    return -smin(-a, -b, k)

def ellipsoid(P, c, r):
    q = (P - np.asarray(c, float)) / np.asarray(r, float)
    k0 = np.linalg.norm(q, axis=-1)
    k1 = np.linalg.norm(q / np.asarray(r, float), axis=-1)
    return k0 * (k0 - 1.0) / np.maximum(k1, 1e-9)

def capsule(P, a, b, r):
    a = np.asarray(a, float); b = np.asarray(b, float)
    pa = P - a; ba = b - a
    h = np.clip((pa @ ba) / (ba @ ba), 0, 1)[..., None]
    return np.linalg.norm(pa - ba * h, axis=-1) - r

def smoothstep(e0, e1, x):
    t = np.clip((x - e0) / (e1 - e0), 0, 1)
    return t * t * (3 - 2 * t)

def unit(v):
    v = np.asarray(v, float); return v / np.linalg.norm(v)

def root(P, origin, direction, length, a0, b0, curve=0.0, mdaxis=(1, 0, 0),
         taper=0.80, groove=0.0):
    """Tapered elliptical root with rounded apex and (distal) apical curvature.
    a0 = half width along mdaxis, b0 = half width perpendicular to it."""
    d = unit(direction)
    u = np.asarray(mdaxis, float); u = unit(u - d * (u @ d))
    v = np.cross(d, u)
    q = P - np.asarray(origin, float)
    s = q @ d
    t = np.clip(s / length, 0, 1)
    prof = (1 - taper * t ** 1.4) * np.sqrt(np.clip(1 - t ** 5, 0, 1)) + 0.06
    a = a0 * prof; b = b0 * prof
    x = q @ u - curve * length * t ** 2.2          # apical third bends
    y = q @ v
    if groove:                                       # longitudinal depressions on proximal sides
        a = a * (1 - groove * np.exp(-(y / (0.35 * b)) ** 2) * smoothstep(0.03, 0.25, t))
    r = np.sqrt((x / a) ** 2 + (y / b) ** 2)
    sd = (r - 1) * np.minimum(a, b)
    sd = np.maximum(sd, -s)                          # top cap (inside crown anyway)
    sd = smax(sd, s - length, 0.3)
    return sd

def superellipse2d(x, y, a, b, n):
    r = (np.abs(x / a) ** n + np.abs(y / b) ** n) ** (1.0 / n)
    return (r - 1) * np.minimum(a, b)

# ------------------------------------------------------------ crown builders
def occlusal_height(x, y, T):
    """Occlusal surface z(x,y): smooth max of cusp cones and marginal ridges,
    so developmental grooves appear where neighbouring cusp slopes meet."""
    k = 0.35
    acc = None
    for (cx, cy, tip, rx, ry, *_rest) in T['cusps']:
        d = np.sqrt(((x - cx) / rx) ** 2 + ((y - cy) / ry) ** 2)
        h = tip - T.get('slope', 1.6) * (np.sqrt(d * d + 0.12) - 0.35)
        e = np.exp(h / k)
        acc = e if acc is None else acc + e
    for (a, b, hgt) in T.get('mridges', []):          # marginal / oblique ridges: (p0, p1, height)
        a = np.asarray(a, float); b = np.asarray(b, float)
        ab = b - a
        tt = np.clip(((x - a[0]) * ab[0] + (y - a[1]) * ab[1]) / (ab @ ab), 0, 1)
        d = np.hypot(x - (a[0] + ab[0] * tt), y - (a[1] + ab[1] * tt))
        h = hgt - 1.1 * d ** 1.2
        acc = acc + np.exp(h / k)
    top = k * np.log(acc)
    for (a, b, depth) in T.get('grooves', []):           # sharpen primary grooves
        a = np.asarray(a, float)[:2]; b = np.asarray(b, float)[:2]
        ab = b - a
        tt = np.clip(((x - a[0]) * ab[0] + (y - a[1]) * ab[1]) / (ab @ ab), 0, 1)
        d = np.hypot(x - (a[0] + ab[0] * tt), y - (a[1] + ab[1] * tt))
        top = top - depth * np.exp(-(d / 0.35) ** 2)
    for (c, depth) in T.get('pits', []):
        d = np.hypot(x - c[0], y - c[1])
        top = top - depth * np.exp(-(d / 0.5) ** 2)
    return top

def posterior_crown(P, T):
    lean = T.get('lean', 0.0)
    x, z = P[..., 0], P[..., 2]
    y = P[..., 1] + lean * np.clip(z, 0, None)
    CL, MD, MDc, BL, BLc = T['CL'], T['MD'], T['MDc'], T['BL'], T['BLc']
    s = np.clip(z / CL, 0, 1)
    a = MDc / 2 + (MD / 2 - MDc / 2) * smoothstep(0, 0.6, s) - 0.07 * MD * smoothstep(0.65, 1, s)
    b_buc = BLc / 2 + (BL / 2 - BLc / 2) * smoothstep(0, 0.30, s) - T.get('buc_taper', 0.12) * BL * smoothstep(0.35, 1, s)
    b_lin = BLc / 2 + (BL / 2 - BLc / 2) * smoothstep(0, 0.50, s) - T.get('lin_taper', 0.10) * BL * smoothstep(0.55, 1, s)
    yc = (b_buc - b_lin) / 2
    b = (b_buc + b_lin) / 2
    n = 2.0 + (T.get('n', 2.4) - 2.0) * smoothstep(0, 0.35, s)   # round at CEJ, boxier above
    sd = superellipse2d(x, y - yc, a, b, n)
    sd = smax(sd, z - occlusal_height(x, y, T), 0.45)
    sd = np.maximum(sd, -z)
    Q = np.stack([x, y, z], axis=-1)
    for (c, r) in T.get('extra_add', []):
        sd = smin(sd, ellipsoid(Q, c, r), 0.6)
    for (c, r) in T.get('extra_sub', []):
        sd = smax(sd, -ellipsoid(Q, c, r), 0.4)
    return sd

def anterior_crown(P, T):
    """Incisor / canine crown: labial convex face, lingual fossa, cingulum."""
    x, y, z = P[..., 0], P[..., 1], P[..., 2]
    CL, MD, MDc, BL, BLc = T['CL'], T['MD'], T['MDc'], T['BL'], T['BLc']
    s = np.clip(z / CL, 0, 1.05)
    a = MDc / 2 + (MD / 2 - MDc / 2) * smoothstep(0, T.get('md_peak', 0.75), s)
    edge = T.get('edge', 0.55)                          # half thickness at incisal edge
    y_lab = BLc / 2 + (BL / 2 - BLc / 2) * smoothstep(0, 0.22, s)
    y_lab = y_lab - (BL / 2 - edge + T.get('edge_shift', 0.0)) * smoothstep(0.25, 1.0, s) ** 1.6
    y_lin = -(BLc / 2 + (BL / 2 - BLc / 2) * smoothstep(0, 0.15, s))
    y_lin = y_lin + (BL / 2 - edge - T.get('edge_shift', 0.0)) * smoothstep(0.12, 0.85, s) ** 0.9
    if T.get('canine'):   # labial ridge and lingual ridge running to the cusp tip
        xr = x - T['tip_x'] * 0.7
        y_lab = y_lab + 0.45 * np.exp(-(xr / 1.4) ** 2) * smoothstep(0.1, 0.55, s)
        y_lin = y_lin - 0.55 * np.exp(-(xr / 1.0) ** 2) * smoothstep(0.25, 0.6, s)
    yc = (y_lab + y_lin) / 2
    b = np.maximum((y_lab - y_lin) / 2, 0.3)
    sd = superellipse2d(x, y - yc, a, b, 2.0 + (T.get('n', 2.3) - 2.0) * smoothstep(0, 0.4, s))
    # incisal outline
    if T.get('canine'):
        tip = T['tip_x']; xm = x - tip
        sm = np.sqrt(xm ** 2 + 0.25)
        slope = np.where(xm > 0, T['m_slope'], T['d_slope'])
        top = CL - slope * (sm - 0.5) - 0.35 * y ** 2   # rounded cusp tip buccolingually
    else:
        xr = x / (MD / 2)
        cm, cd = T.get('corner_m', 0.3), T.get('corner_d', 0.8)
        corner = np.where(xr > 0, cm, cd)
        top = CL - corner * np.clip(np.abs(xr) - 0.45, 0, None) ** 2 / 0.3
    sd = smax(sd, z - top, 0.35)
    sd = np.maximum(sd, -z)
    # cingulum
    cg = T.get('cingulum', 1.0)
    sd = smin(sd, ellipsoid(P, (0, -BLc / 2 + 0.25, 0.22 * CL), (MDc * 0.30, 0.8 * cg, 1.7 * cg)), 1.4)
    # lingual fossa bounded by marginal ridges
    fz = 0.58 * CL
    sf = 0.58
    ylin_f = -(BLc / 2 + (BL / 2 - BLc / 2)) + (BL / 2 - edge - T.get('edge_shift', 0.0)) * float(smoothstep(0.12, 0.85, sf)) ** 0.9
    fy = ylin_f - 0.9 + 0.45 * T.get('fossa', 1.0)
    if T.get('canine'):
        for sx in (-1, 1):
            sd = smax(sd, -ellipsoid(P, (T['tip_x'] * 0.7 + sx * MD * 0.2, fy, fz), (MD * 0.13, 1.0, 0.24 * CL)), 0.4)
    else:
        sd = smax(sd, -ellipsoid(P, (0, fy, fz), (MD * 0.28, 1.0, 0.26 * CL)), 0.5)
    return sd

# ------------------------------------------------------------------ catalogue
def catalogue():
    T = {}
    # ---------------- maxillary anteriors
    T['U1'] = dict(name='Maxillary central incisor', he='חותכת מרכזית עליונה', kind='ant',
                   CL=10.5, RL=13, MD=8.5, MDc=7.0, BL=7.0, BLc=6.0, corner_m=0.15, corner_d=0.9,
                   edge=0.6, roots=[dict(o=(0, 0, 1), d=(0, 0.08, -1), L=14, a=3.3, b=2.9, curve=0.04, taper=0.82)])
    T['U2'] = dict(name='Maxillary lateral incisor', he='חותכת צידית עליונה', kind='ant',
                   CL=9.0, RL=13, MD=6.5, MDc=5.0, BL=6.0, BLc=5.0, corner_m=0.5, corner_d=2.0,
                   edge=0.5, fossa=1.15, cingulum=1.1,
                   roots=[dict(o=(0, 0, 1), d=(0, 0.06, -1), L=14, a=2.4, b=2.5, curve=0.14, taper=0.85)])
    T['U3'] = dict(name='Maxillary canine', he='ניב עליון', kind='ant', canine=True,
                   CL=10.0, RL=17, MD=7.5, MDc=5.5, BL=8.0, BLc=7.0, tip_x=0.5, m_slope=0.62, d_slope=0.48,
                   edge=0.6, fossa=0.3, md_peak=0.62, cingulum=1.3,
                   roots=[dict(o=(0, 0, 1), d=(0, 0.05, -1), L=18, a=2.7, b=3.5, curve=0.07, taper=0.84, groove=0.12)])
    # ---------------- mandibular anteriors
    T['L1'] = dict(name='Mandibular central incisor', he='חותכת מרכזית תחתונה', kind='ant',
                   CL=9.0, RL=12.5, MD=5.0, MDc=3.5, BL=6.0, BLc=5.3, corner_m=0.08, corner_d=0.08,
                   edge=0.5, fossa=0.6, cingulum=0.7, edge_shift=0.3,
                   roots=[dict(o=(0, 0, 1), d=(0, 0, -1), L=13.5, a=1.7, b=2.65, curve=0.02, taper=0.85, groove=0.25)])
    T['L2'] = dict(name='Mandibular lateral incisor', he='חותכת צידית תחתונה', kind='ant',
                   CL=9.5, RL=14, MD=5.5, MDc=4.0, BL=6.5, BLc=5.8, corner_m=0.1, corner_d=0.45,
                   edge=0.5, fossa=0.65, cingulum=0.75, edge_shift=0.3,
                   roots=[dict(o=(0, 0, 1), d=(0, 0, -1), L=15, a=1.95, b=2.9, curve=0.06, taper=0.85, groove=0.25)])
    T['L3'] = dict(name='Mandibular canine', he='ניב תחתון', kind='ant', canine=True,
                   CL=11.0, RL=16, MD=7.0, MDc=5.5, BL=7.5, BLc=7.0, tip_x=0.9, m_slope=0.85, d_slope=0.45,
                   edge=0.55, md_peak=0.7, cingulum=0.9, fossa=0.3, edge_shift=0.2,
                   roots=[dict(o=(0, 0, 1), d=(0, 0, -1), L=17, a=2.6, b=3.4, curve=0.05, taper=0.84, groove=0.2)])
    # cusps: (x, y, tip height, rx, ry)   mridges: ((x0,y0), (x1,y1), height)
    # grooves: ((x0,y0), (x1,y1), depth)   pits: ((x,y), depth)
    # ---------------- maxillary premolars
    CL = 8.5
    T['U4'] = dict(name='Maxillary first premolar', he='מלתעה ראשונה עליונה', kind='post',
                   CL=CL, RL=14, MD=7.0, MDc=5.0, BL=9.0, BLc=8.0, n=2.2,
                   cusps=[(-0.3, 2.0, CL, 2.4, 2.0),           # buccal, tip slightly distal
                          (0.4, -2.1, CL - 0.9, 2.2, 1.9)],    # palatal, shorter
                   mridges=[((2.6, 1.5), (2.6, -1.6), CL - 1.4), ((-2.6, 1.5), (-2.6, -1.6), CL - 1.3)],
                   grooves=[((2.2, -0.1), (-2.2, -0.1), 0.4),
                            ((2.2, -0.1), (3.7, -0.5), 0.5)],  # mesial marginal groove
                   pits=[((2.0, -0.1), 0.3), ((-2.0, -0.1), 0.3)],
                   extra_sub=[((3.15, 0.0, 1.6), (0.6, 1.6, 2.6))],   # mesial crown concavity
                   roots=[dict(o=(0, 1.8, 1), d=(0, 0.13, -1), L=14, a=2.3, b=1.9, curve=0.06, taper=0.8),
                          dict(o=(0, -1.8, 1), d=(0, -0.12, -1), L=13.5, a=2.3, b=1.9, curve=0.04, taper=0.8)],
                   trunk=5.0)
    T['U5'] = dict(name='Maxillary second premolar', he='מלתעה שנייה עליונה', kind='post',
                   CL=CL, RL=14, MD=7.0, MDc=5.0, BL=9.0, BLc=8.0, n=2.2,
                   cusps=[(0.0, 2.0, CL, 2.4, 2.0), (0.0, -2.0, CL - 0.2, 2.4, 2.0)],   # almost equal cusps
                   mridges=[((2.6, 1.5), (2.6, -1.6), CL - 1.3), ((-2.6, 1.5), (-2.6, -1.6), CL - 1.3)],
                   grooves=[((1.1, 0.0), (-1.1, 0.0), 0.35)],                          # short central groove
                   pits=[((1.6, 0.0), 0.25), ((-1.6, 0.0), 0.25)],
                   roots=[dict(o=(0, 0, 1), d=(0, 0, -1), L=15, a=2.4, b=3.8, curve=0.09, taper=0.75, groove=0.15)])
    # ---------------- mandibular premolars (crowns lean lingually)
    CL = 8.5
    T['L4'] = dict(name='Mandibular first premolar', he='מלתעה ראשונה תחתונה', kind='post', lean=0.10,
                   CL=CL, RL=14, MD=7.0, MDc=5.0, BL=7.5, BLc=6.5, n=2.0, buc_taper=0.08, lin_taper=0.16,
                   cusps=[(0.1, 0.9, CL, 2.4, 2.0),                 # dominant buccal cusp
                          (0.4, -2.3, CL - 2.5, 1.4, 1.1)],          # small, non-functional lingual cusp
                   mridges=[((0.1, 0.4), (0.35, -1.7), CL - 2.3),    # transverse ridge
                            ((2.6, 0.6), (2.3, -1.9), CL - 2.6), ((-2.6, 0.6), (-2.3, -1.9), CL - 2.4)],
                   grooves=[((1.3, -0.9), (2.5, -2.8), 0.4)],        # mesiolingual groove
                   pits=[((1.4, -0.8), 0.5), ((-1.4, -0.8), 0.5)],
                   roots=[dict(o=(0, 0, 1), d=(0, 0, -1), L=15, a=2.4, b=3.1, curve=0.07, taper=0.78)])
    T['L5'] = dict(name='Mandibular second premolar', he='מלתעה שנייה תחתונה', kind='post', lean=0.08,
                   CL=8.0, RL=14.5, MD=7.0, MDc=5.0, BL=8.0, BLc=7.0, n=2.3,
                   cusps=[(0.0, 1.6, 8.0, 2.4, 2.0),                 # buccal
                          (1.4, -2.0, 7.4, 1.7, 1.6),                # mesiolingual
                          (-1.5, -2.0, 7.0, 1.5, 1.4)],              # distolingual (smaller)
                   mridges=[((2.7, 1.3), (2.6, -1.8), 6.7), ((-2.7, 1.3), (-2.6, -1.8), 6.5)],
                   grooves=[((2.0, 0.0), (-2.0, 0.0), 0.35), ((0.0, -0.1), (-0.1, -2.9), 0.35)],   # Y pattern
                   pits=[((0.0, 0.0), 0.3)],
                   roots=[dict(o=(0, 0, 1), d=(0, 0, -1), L=15.5, a=2.5, b=3.3, curve=0.06, taper=0.78)])
    # ---------------- maxillary molars
    T['U6'] = dict(name='Maxillary first molar', he='טוחנת ראשונה עליונה', kind='post',
                   CL=7.5, RL=13, MD=10.0, MDc=8.0, BL=11.0, BLc=10.0, n=2.6,
                   cusps=[(2.4, 2.7, 7.3, 2.4, 2.4),     # mesiobuccal
                          (-2.3, 2.8, 7.0, 2.2, 2.2),    # distobuccal
                          (2.0, -2.4, 7.8, 2.9, 2.7),    # mesiopalatal (largest)
                          (-2.7, -2.9, 6.5, 2.0, 2.0)],  # distopalatal (smallest)
                   mridges=[((2.0, -2.4), (-2.3, 2.8), 5.9),                     # oblique ridge
                            ((4.1, 2.4), (3.9, -2.6), 6.0), ((-4.0, 2.4), (-3.7, -2.4), 5.7)],
                   grooves=[((3.3, 0.3), (0.3, 0.6), 0.4), ((0.0, 0.6), (0.2, 4.8), 0.45),
                            ((-1.0, -0.6), (-3.3, -1.8), 0.45), ((-3.3, -1.8), (-3.0, -5.2), 0.45)],
                   pits=[((0.4, 0.6), 0.4), ((-1.8, -1.0), 0.3)],
                   extra_add=[((2.4, -5.35, 3.9), (1.5, 1.0, 1.7))],     # cusp of Carabelli
                   roots=[dict(o=(2.0, 2.0, 1), d=(0.14, 0.12, -1), L=12.5, a=1.6, b=2.6, curve=0.12, taper=0.72),   # MB
                          dict(o=(-2.0, 2.0, 1), d=(-0.14, 0.1, -1), L=11.5, a=1.5, b=1.9, curve=-0.02, taper=0.72), # DB
                          dict(o=(0, -2.5, 1), d=(0, -0.24, -1), L=13.5, a=2.6, b=2.1, curve=0.0, taper=0.72)],     # palatal
                   trunk=4.0)
    T['U7'] = dict(name='Maxillary second molar', he='טוחנת שנייה עליונה', kind='post',
                   CL=7.0, RL=12, MD=9.0, MDc=7.0, BL=11.0, BLc=10.0, n=2.5,
                   cusps=[(2.1, 2.7, 6.8, 2.4, 2.4),     # MB
                          (-2.1, 2.6, 6.2, 1.9, 1.9),    # DB (smaller)
                          (1.6, -2.3, 7.3, 3.0, 2.8),    # MP (dominant)
                          (-2.7, -2.7, 5.4, 1.4, 1.5)],  # DP (much reduced)
                   mridges=[((1.6, -2.3), (-2.1, 2.6), 5.4),
                            ((3.6, 2.4), (3.4, -2.5), 5.6), ((-3.5, 2.0), (-3.3, -2.2), 5.2)],
                   grooves=[((3.0, 0.3), (0.2, 0.6), 0.4), ((0.0, 0.6), (0.1, 4.8), 0.4),
                            ((-1.0, -0.6), (-3.1, -1.6), 0.4)],
                   pits=[((0.3, 0.6), 0.35)],
                   roots=[dict(o=(1.6, 2.0, 1), d=(0.05, 0.12, -1), L=11.5, a=1.5, b=2.4, curve=0.15, taper=0.72),
                          dict(o=(-1.8, 1.9, 1), d=(-0.08, 0.1, -1), L=10.5, a=1.4, b=1.8, curve=0.08, taper=0.72),
                          dict(o=(0, -2.4, 1), d=(-0.05, -0.2, -1), L=12.5, a=2.3, b=2.0, curve=0.05, taper=0.72)],
                   trunk=4.5)
    # ---------------- mandibular molars
    T['L6'] = dict(name='Mandibular first molar', he='טוחנת ראשונה תחתונה', kind='post', lean=0.06,
                   CL=7.5, RL=14, MD=11.0, MDc=9.0, BL=10.5, BLc=9.0, n=2.5, buc_taper=0.16,
                   cusps=[(3.3, 2.4, 7.1, 2.2, 2.2),     # mesiobuccal
                          (0.0, 2.7, 7.0, 2.1, 2.1),     # distobuccal
                          (-3.5, 1.5, 6.3, 1.6, 1.6),    # distal (smallest)
                          (2.8, -2.6, 7.7, 2.4, 2.3),    # mesiolingual (highest)
                          (-2.2, -2.6, 7.4, 2.3, 2.2)],  # distolingual
                   mridges=[((4.5, 2.0), (4.4, -2.4), 5.9), ((-4.5, 1.4), (-4.3, -2.2), 5.6)],
                   grooves=[((4.0, -0.1), (-4.0, 0.2), 0.4), ((1.6, 0.0), (1.8, 5.0), 0.4),
                            ((-1.7, 0.1), (-2.5, 4.6), 0.4), ((0.3, 0.0), (0.4, -5.0), 0.4)],
                   pits=[((0.3, 0.0), 0.4)],
                   roots=[dict(o=(2.6, 0, 1), d=(0.12, 0, -1), L=14, a=1.9, b=3.8, curve=0.12, taper=0.72, groove=0.2),  # mesial
                          dict(o=(-2.6, 0, 1), d=(-0.16, 0, -1), L=13, a=1.8, b=3.3, curve=0.05, taper=0.72)],          # distal
                   trunk=3.0)
    T['L7'] = dict(name='Mandibular second molar', he='טוחנת שנייה תחתונה', kind='post', lean=0.06,
                   CL=7.0, RL=13, MD=10.5, MDc=8.0, BL=10.0, BLc=9.0, n=2.7, buc_taper=0.16,
                   cusps=[(2.6, 2.3, 6.7, 2.4, 2.2), (-2.6, 2.3, 6.5, 2.3, 2.2),
                          (2.6, -2.4, 7.2, 2.4, 2.2), (-2.6, -2.4, 7.0, 2.3, 2.1)],
                   mridges=[((4.3, 2.0), (4.2, -2.2), 5.5), ((-4.3, 2.0), (-4.2, -2.2), 5.3)],
                   grooves=[((3.8, 0.0), (-3.8, 0.0), 0.4), ((0.0, 0.0), (0.0, 4.8), 0.4),
                            ((0.0, 0.0), (0.0, -4.8), 0.4)],                      # "+" pattern
                   pits=[((0.0, 0.0), 0.4)],
                   roots=[dict(o=(2.2, 0, 1), d=(-0.02, 0, -1), L=13, a=1.8, b=3.5, curve=0.12, taper=0.72),
                          dict(o=(-2.2, 0, 1), d=(-0.14, 0, -1), L=12.5, a=1.7, b=3.1, curve=0.08, taper=0.72)],
                   trunk=4.0)
    return T

# ------------------------------------------------------------------ assembly
def tooth_sdf(P, T):
    if T['kind'] == 'ant':
        sd = anterior_crown(P, T)
    else:
        sd = posterior_crown(P, T)
    rs = None
    if T.get('trunk'):
        rs = root(P, (0, 0, 1), (0, 0, -1), T['trunk'] + 1 + 2.0, T['MDc'] / 2, T['BLc'] / 2,
                  taper=0.10)
        rs = smax(rs, -(P[..., 2] + T['trunk']), 0.8)    # flat furcation roof
    for R in T['roots']:
        ra, rb = (T['MDc'] / 2, T['BLc'] / 2) if len(T['roots']) == 1 else (R['a'], R['b'])
        r = root(P, R['o'], R['d'], R['L'] + 1, ra, rb, curve=R.get('curve', 0.0) * -1.0,
                 taper=R.get('taper', 0.8), groove=R.get('groove', 0.0))
        rs = r if rs is None else smin(rs, r, 0.9 if T.get('trunk') else 0.6)
    # cervical blend (CEJ constriction) between crown and roots
    return smin(sd, rs, 0.25)

def build_mesh(T, voxel, faces):
    lo = np.array([-(T['MD'] / 2 + 4.5), -(T['BL'] / 2 + 6.5), -(T['RL'] + 4)])
    hi = np.array([T['MD'] / 2 + 4.5, T['BL'] / 2 + 6.5, T['CL'] + 2])
    axes = [np.arange(l, h + voxel, voxel) for l, h in zip(lo, hi)]
    X, Y, Z = np.meshgrid(*axes, indexing='ij')
    P = np.stack([X, Y, Z], axis=-1)
    F = tooth_sdf(P, T)
    F[0, :, :] = F[-1, :, :] = F[:, 0, :] = F[:, -1, :] = F[:, :, 0] = F[:, :, -1] = 1.0
    v, f, _, _ = marching_cubes(F, 0.0, spacing=(voxel,) * 3)
    v = v + lo
    m = trimesh.Trimesh(v, f[:, ::-1], process=True)
    parts = m.split(only_watertight=False)
    m = max(parts, key=lambda p: p.area)
    full = m
    if len(m.faces) > faces:
        m = m.simplify_quadric_decimation(face_count=faces)
        m.merge_vertices(); m.remove_unreferenced_vertices()
        if not m.is_watertight:
            for f2 in (faces * 2, faces * 4):
                if f2 >= len(full.faces): continue
                m = full.simplify_quadric_decimation(face_count=f2)
                m.merge_vertices()
                if m.is_watertight: break
            else:
                m = full
    if not m.is_watertight:
        trimesh.repair.fill_holes(m)
    trimesh.repair.fix_normals(m)
    if m.volume < 0:
        m.invert()
    return m

# FDI numbering: quadrant 1 UR, 2 UL, 3 LL, 4 LR.  Base frame == quadrants 2 & 4.
FDI = {}
for q, jaw in ((1, 'U'), (2, 'U'), (3, 'L'), (4, 'L')):
    for i in range(1, 8):
        FDI[10 * q + i] = (jaw + str(i), q in (1, 3))

SIDE_HE = {1: 'ימין עליון', 2: 'שמאל עליון', 3: 'שמאל תחתון', 4: 'ימין תחתון'}

def mirrored(m):
    m = m.copy()
    m.apply_transform(np.diag([-1, 1, 1, 1]))
    m.invert() if m.volume < 0 else None
    trimesh.repair.fix_normals(m)
    return m

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--voxel', type=float, default=0.12)
    ap.add_argument('--faces', type=int, default=20000)
    ap.add_argument('--out', default=os.path.join(os.path.dirname(os.path.abspath(__file__)), 'stl'))
    ap.add_argument('--only', default='')
    a = ap.parse_args()
    cat = catalogue()
    os.makedirs(os.path.join(a.out, 'single'), exist_ok=True)
    base = {}
    keys = [k for k in cat if not a.only or k in a.only.split(',')]
    for k in keys:
        m = build_mesh(cat[k], a.voxel, a.faces)
        base[k] = m
        print(f'{k:3s} {cat[k]["name"]:30s} faces={len(m.faces):6d} watertight={m.is_watertight} vol={m.volume:7.1f}mm3')
    info = {}
    meshes = {}
    for n, (k, mirror) in sorted(FDI.items()):
        if k not in base: continue
        m = mirrored(base[k]) if mirror else base[k].copy()
        meshes[n] = m
        slug = cat[k]['name'].lower().replace(' ', '_')
        fn = f'{n}_{slug}.stl'
        m.export(os.path.join(a.out, 'single', fn))
        info[n] = dict(file=fn, name=cat[k]['name'], he=cat[k]['he'], side=SIDE_HE[n // 10],
                       roots=len(cat[k]['roots']))
    # print plates: one jaw per plate, teeth upright in arch order (17..11 | 21..27)
    for jaw, quads in (('maxilla_upper', (1, 2)), ('mandible_lower', (4, 3))):
        order = [10 * quads[0] + i for i in range(7, 0, -1)] + [10 * quads[1] + i for i in range(1, 8)]
        if not all(n in meshes for n in order): continue
        plate, x = [], 0.0
        for idx, n in enumerate(order):
            m = meshes[n].copy()
            b = m.bounds
            row = 0 if idx < 7 else 1
            if idx == 7: x = 0.0
            m.apply_translation([x - b[0][0], row * 24.0 - (b[0][1] + b[1][1]) / 2, -b[0][2]])
            x += (b[1][0] - b[0][0]) + 4.0
            plate.append(m)
        trimesh.util.concatenate(plate).export(os.path.join(a.out, f'set_{jaw}_14_teeth.stl'))
    with open(os.path.join(a.out, 'index.json'), 'w', encoding='utf-8') as fh:
        json.dump(info, fh, ensure_ascii=False, indent=1)

if __name__ == '__main__':
    main()
