#!/usr/bin/env python3
"""
Procedural generator of the permanent human dentition (no third molars) for 3D printing.

Each tooth is a signed-distance field built from anatomical parameters:
  * crown cross-sections that follow measured profiles (heights of contour, contact
    areas, labial/lingual convexities, lingual convergence, rhomboid molar outlines),
  * a curved cemento-enamel junction (CEJ) with a thin enamel bulge above it,
  * an occlusal height field made of rounded cusps, triangular ridges, marginal and
    oblique ridges, fine developmental grooves, pits and fossae,
  * roots that stay broad in the cervical half and taper to a blunt apex, with apical
    curvature, proximal concavities, root trunks and furcation grooves.
The field is meshed with marching cubes, decimated and exported as STL (mm, real size).

Local tooth frame:  +x = mesial,  +y = buccal/labial,  +z = occlusal/incisal,
CEJ (facial) at z = 0, roots towards -z.  This handedness equals the patient's
upper-left / lower-right teeth; quadrants 1 and 3 are mirrored.
Average dimensions follow Wheeler's Dental Anatomy.

Usage:  python3 generate_teeth.py [--voxel 0.09] [--faces 40000] [--only U6,L6]
"""
import argparse, json, os
import numpy as np
import trimesh
from scipy.interpolate import PchipInterpolator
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

def profile(points):
    """Smooth monotone-preserving curve through control points (s, value)."""
    s, v = zip(*points)
    f = PchipInterpolator(s, v)
    return lambda x: f(np.clip(x, s[0], s[-1]))

def seg_dist(x, y, a, b):
    a = np.asarray(a, float); b = np.asarray(b, float); ab = b - a
    t = np.clip(((x - a[0]) * ab[0] + (y - a[1]) * ab[1]) / (ab @ ab), 0, 1)
    return np.hypot(x - (a[0] + ab[0] * t), y - (a[1] + ab[1] * t))

def section_sd(x, y, xc, a, yc, b, n, conv=0.0, shear=0.0):
    """Rounded (super-elliptic) cross-section; conv>0 narrows the lingual half,
    shear turns the outline into a rhomboid."""
    v = (y - yc) / b
    xe = x - xc - shear * (y - yc)
    ae = a * (1 - conv * 0.5 * (1 - np.clip(v, -1.0, 1.0)))
    r = (np.abs(xe / ae) ** n + np.abs(v) ** n) ** (1.0 / n)
    return (r - 1) * np.minimum(ae, b)

def cej_height(x, y, T):
    """Cervical line: lowest on the facial/lingual, curving occlusally on the
    proximal surfaces (more on mesial than distal, more on anteriors)."""
    hm, hd = T['cej']
    xn = x / (T['MDc'] / 2); yn = y / (T['BLc'] / 2)
    c = np.abs(xn) / np.sqrt(xn ** 2 + yn ** 2 + 1e-9)
    return np.where(x > 0, hm, hd) * c ** T.get('cej_p', 2.5)

def root(P, origin, direction, length, a0, b0, curve=0.0, mdaxis=(1, 0, 0),
         taper=0.6, groove=0.0, tri=0.0):
    """Root: broad in the cervical half, tapering to a blunt apex.
    curve>0 bends the apical third distally; groove = proximal concavity depth (fraction);
    tri>0 makes the buccal/labial side of the section wider (triangular roots)."""
    d = unit(direction)
    u = np.asarray(mdaxis, float); u = unit(u - d * (u @ d))
    v = np.cross(d, u)
    q = P - np.asarray(origin, float)
    s = q @ d
    t = np.clip(s / length, 0, 1)
    prof = (1 - taper * t ** 2) * np.sqrt(np.clip(1 - t ** 4, 0, 1)) + 0.03
    a = a0 * prof; b = b0 * prof
    x = q @ u + curve * length * t ** 2.5
    y = q @ v
    if v[1] < 0: y = -y                              # keep +y = buccal side of the section
    if tri:
        a = a * (1 + tri * np.clip(y / b, -1, 1) * smoothstep(0.02, 0.3, t))
    if groove:
        a = a * (1 - groove * np.exp(-(y / (0.4 * b)) ** 2) * smoothstep(0.03, 0.3, t))
    r = np.sqrt((x / a) ** 2 + (y / b) ** 2)
    sd = (r - 1) * np.minimum(a, b)
    sd = np.maximum(sd, -s)
    sd = smax(sd, s - length, 0.3)
    return sd

# ------------------------------------------------------------ anterior crown
def anterior_crown(P, T):
    x, y, z = P[..., 0], P[..., 1], P[..., 2]
    CL, MD, MDc, BL, BLc = T['CL'], T['MD'], T['MDc'], T['BL'], T['BLc']
    s = np.clip(z / CL, 0, 1.1)
    canine = T.get('canine', False)
    sm, sdi = T['contact']
    grow = lambda s1: profile([(0, MDc / 2), (0.45 * s1, MDc / 2 + 0.62 * (MD - MDc) / 2), (s1, MD / 2), (1.1, MD / 2)])(s)
    am, ad = grow(sm), grow(sdi)
    if canine:   # beyond the contact areas the outline converges into the cusp ridges
        am = am - 0.35 * smoothstep(sm, 1.0, s) ** 2
        ad = ad - 0.55 * smoothstep(sdi, 1.0, s) ** 2
    else:        # rounded incisal angles (radius in mm)
        def corner(R):
            zz = np.clip(z - (CL - R), 0, R)
            return R - np.sqrt(np.clip(R * R - zz * zz, 0, None))
        Rm, Rd = T['round']
        am = am - corner(Rm); ad = ad - corner(Rd)
    xc = (am - ad) / 2
    a = (am + ad) / 2
    ye, eh = T['edge_y'], T['edge']
    dl = 0.45 * (BL - BLc); dli = (BL - BLc) - dl
    lmax, emax = BLc / 2 + dl, ye + eh
    lmin, emin = -(BLc / 2 + dli), ye - eh
    lab = profile([(0, BLc / 2), (T.get('lab_peak', 0.2), lmax),
                   (0.6, lmax - 0.3 * (lmax - emax)), (0.85, lmax - 0.65 * (lmax - emax)),
                   (1.0, emax), (1.1, emax - 0.1)])(s)
    lin = profile([(0, -BLc / 2), (0.26, lmin), (0.6, lmin + 0.45 * (emin - lmin)),
                   (0.85, lmin + 0.75 * (emin - lmin)), (1.0, emin), (1.1, emin + 0.1)])(s)
    u = (x - xc) / a
    if canine:   # labial ridge and lingual ridge running to the cusp tip
        xr = x - T['tip_x'] * 0.8
        lab = lab + 0.35 * np.exp(-(xr / 1.5) ** 2) * smoothstep(0.1, 0.6, s)
        lin = lin - 0.5 * np.exp(-(xr / 1.0) ** 2) * smoothstep(0.2, 0.65, s)
    # labial developmental depressions between the three facial lobes
    dep = T.get('depress', 0.0)
    if dep:
        for sx in (-1, 1):
            lab = lab - dep * np.exp(-((u - sx * 0.36) / 0.16) ** 2) * smoothstep(0.3, 0.7, s) * (1 - smoothstep(0.85, 1.0, s))
    # lingual fossa bounded by mesial and distal marginal ridges
    win = np.exp(-(u / T.get('fossa_w', 0.55)) ** 6)
    if canine:
        win = win * (1 - np.exp(-((x - T['tip_x'] * 0.8) / 0.9) ** 2))
    lin = lin + T['fossa'] * win * np.exp(-((s - 0.6) / 0.2) ** 2)
    # cingulum
    cx = T.get('cing_x', -0.15) * a
    lin = lin - T['cing'] * np.exp(-((s - 0.24) / 0.14) ** 2) * np.exp(-((x - cx) / (0.45 * a)) ** 2)
    yc = (lab + lin) / 2
    b = np.maximum((lab - lin) / 2, 0.25)
    n = 2.0 + (T.get('n', 2.4) - 2.0) * smoothstep(0, 0.4, s)
    sd = section_sd(x, y, xc, a, yc, b, n, conv=T.get('conv', 0.2) * smoothstep(0, 0.4, s))
    sd = sd - T.get('enamel', 0.12) * smoothstep(0.0, 1.6, z - cej_height(x, y, T))
    if canine:
        xm = x - T['tip_x']
        sm2 = np.sqrt(xm ** 2 + 0.3)
        slope = np.where(xm > 0, T['m_slope'], T['d_slope'])
        top = CL - slope * (sm2 - np.sqrt(0.3)) - 0.3 * (y - ye) ** 2
        sd = smax(sd, z - top, 0.5)
    else:
        top = CL - T.get('edge_curve', 0.0) * u ** 2
        sd = smax(sd, z - top, 0.35)
    return np.maximum(sd, -z)

# ----------------------------------------------------------- posterior crown
def occlusal_height(x, y, T):
    """z of the occlusal surface: smooth union of cusp lobes (each with a triangular
    ridge) and marginal/oblique ridges; grooves form where lobes meet."""
    k = T.get('k_occ', 0.2)
    gy = T.get('groove_y', 0.0)
    hs = []
    for c in T['cusps']:
        cx, cy, tip, rx, ry = c[:5]
        dx, dy = x - cx, y - cy
        rho = np.sqrt((dx / rx) ** 2 + (dy / ry) ** 2)
        cc = 0.5
        h = tip - T.get('slope', 1.75) * (np.sqrt(rho ** 2 + cc ** 2) - cc)
        tx, ty = cx * 0.55 - cx, gy - cy                 # triangular ridge towards the central groove
        L = np.hypot(tx, ty); vx, vy = tx / L, ty / L
        along = dx * vx + dy * vy
        perp = np.abs(dx * vy - dy * vx)
        h = h + T.get('tri_ridge', 0.4) * np.exp(-(perp / 0.75) ** 2) * smoothstep(-0.4, 0.6, along) \
                * (1 - smoothstep(0.55 * L, 1.0 * L, along))
        hs.append(h)
    for (a, b, hgt) in T.get('mridges', []):
        d = seg_dist(x, y, a, b)
        hs.append(hgt - 1.4 * d ** 1.7)
    H = np.stack(hs)
    m = H.max(axis=0)
    top = m + k * np.log(np.exp((H - m) / k).sum(axis=0))
    for (a, b, depth) in T.get('grooves', []):
        top = top - 0.75 * depth * np.exp(-(seg_dist(x, y, a, b) / 0.32) ** 2)
    for (c, depth) in T.get('pits', []):
        top = top - depth * np.exp(-(np.hypot(x - c[0], y - c[1]) / 0.4) ** 2)
    return top

def posterior_crown(P, T):
    lean = T.get('lean', 0.0)
    x, z = P[..., 0], P[..., 2]
    y = P[..., 1] + lean * np.clip(z, 0, None)
    CL, MD, MDc, BL, BLc = T['CL'], T['MD'], T['MDc'], T['BL'], T['BLc']
    s = np.clip(z / CL, 0, 1.1)
    ramp = smoothstep(0, 0.4, s)
    shear = T.get('shear', 0.0) * ramp
    xs = x - shear * y                                   # unsheared frame for occlusal features
    a = MDc / 2 + (MD / 2 - MDc / 2) * smoothstep(0, T.get('md_peak', 0.65), s) \
        - T.get('md_occ', 0.05) * MD * smoothstep(0.75, 1.05, s)
    hb = (BL - BLc) / 2
    bb = profile([(0, BLc / 2), (T.get('buc_peak', 0.28), BLc / 2 + hb),
                  (1.1, BLc / 2 + hb - T.get('buc_taper', 0.12) * BL)])(s)
    bl = profile([(0, BLc / 2), (T.get('lin_peak', 0.5), BLc / 2 + hb),
                  (1.1, BLc / 2 + hb - T.get('lin_taper', 0.1) * BL)])(s)
    for (gx, amp) in T.get('buc_ridges', []):            # vertical buccal ridges of cusps
        bb = bb + amp * np.exp(-((xs - gx) / 1.3) ** 2) * smoothstep(0.25, 0.85, s)
    for (gx, s0, amp) in T.get('buc_grooves', []):       # buccal developmental grooves + pits
        bb = bb - amp * np.exp(-((xs - gx) / 0.45) ** 2) * smoothstep(s0, s0 + 0.25, s)
        bb = bb - 0.6 * amp * np.exp(-((xs - gx) / 0.45) ** 2) * np.exp(-((s - s0) / 0.06) ** 2)
    for (gx, s0, amp) in T.get('lin_grooves', []):
        bl = bl - amp * np.exp(-((xs - gx) / 0.45) ** 2) * smoothstep(s0, s0 + 0.25, s)
    yc = (bb - bl) / 2
    b = (bb + bl) / 2
    n = 2.0 + (T.get('n', 2.4) - 2.0) * ramp
    sd = section_sd(x, y, 0.0, a, yc, b, n, conv=T.get('conv', 0.1) * ramp, shear=shear)
    sd = sd - T.get('enamel', 0.15) * smoothstep(0.0, 1.4, z - cej_height(x, y, T))
    sd = smax(sd, z - occlusal_height(xs, y, T), 0.4)
    Q = np.stack([xs, y, z], axis=-1)
    for (c, r) in T.get('extra_add', []):
        sd = smin(sd, ellipsoid(Q, c, r), 0.6)
    for (c, r) in T.get('extra_sub', []):
        sd = smax(sd, -ellipsoid(Q, c, r), 0.4)
    return np.maximum(sd, -z)

# ------------------------------------------------------------------ catalogue
def catalogue():
    T = {}
    # ======================= anteriors =======================
    T['U1'] = dict(name='Maxillary central incisor', he='חותכת מרכזית עליונה', kind='ant',
                   CL=10.5, RL=13, MD=8.5, MDc=7.0, BL=7.0, BLc=6.0, cej=(3.5, 2.5),
                   contact=(0.85, 0.7), round=(0.5, 1.6), edge=0.55, edge_y=0.4,
                   fossa=0.55, cing=0.35, depress=0.12, n=2.6, conv=0.18,
                   roots=[dict(o=(0, 0, 1), d=(0, 0.06, -1), L=14, taper=0.62, curve=0.03, tri=0.15)])
    T['U2'] = dict(name='Maxillary lateral incisor', he='חותכת צידית עליונה', kind='ant',
                   CL=9.0, RL=13, MD=6.5, MDc=5.0, BL=6.0, BLc=5.0, cej=(3.0, 2.0),
                   contact=(0.8, 0.62), round=(1.0, 2.1), edge=0.5, edge_y=0.3, conv=0.3,
                   fossa=0.75, cing=0.45, depress=0.05, n=2.4,
                   roots=[dict(o=(0, 0, 1), d=(0, 0.05, -1), L=14, taper=0.66, curve=0.13)])
    T['U3'] = dict(name='Maxillary canine', he='ניב עליון', kind='ant', canine=True,
                   CL=10.0, RL=17, MD=7.5, MDc=5.5, BL=8.0, BLc=7.0, cej=(2.5, 1.5),
                   contact=(0.72, 0.55), tip_x=0.5, m_slope=0.55, d_slope=0.62,
                   edge=0.6, edge_y=0.3, conv=0.3, fossa=0.45, cing=0.55, n=2.3,
                   roots=[dict(o=(0, 0, 1), d=(0, 0.04, -1), L=18, taper=0.66, curve=0.07, groove=0.1)])
    T['L1'] = dict(name='Mandibular central incisor', he='חותכת מרכזית תחתונה', kind='ant',
                   CL=9.0, RL=12.5, MD=5.0, MDc=3.5, BL=6.0, BLc=5.3, cej=(3.0, 3.0),
                   contact=(0.88, 0.88), round=(0.25, 0.25), edge=0.45, edge_y=-0.45, conv=0.12,
                   fossa=0.3, cing=0.25, n=2.4, lab_convex=0.3,
                   roots=[dict(o=(0, 0, 1), d=(0, 0, -1), L=13.5, taper=0.62, curve=0.02, groove=0.28)])
    T['L2'] = dict(name='Mandibular lateral incisor', he='חותכת צידית תחתונה', kind='ant',
                   CL=9.5, RL=14, MD=5.5, MDc=4.0, BL=6.5, BLc=5.8, cej=(3.0, 3.0),
                   contact=(0.88, 0.78), round=(0.3, 0.8), edge=0.45, edge_y=-0.45, conv=0.12,
                   fossa=0.35, cing=0.3, n=2.4, lab_convex=0.3,
                   roots=[dict(o=(0, 0, 1), d=(0, 0, -1), L=15, taper=0.62, curve=0.06, groove=0.28)])
    T['L3'] = dict(name='Mandibular canine', he='ניב תחתון', kind='ant', canine=True,
                   CL=11.0, RL=16, MD=7.0, MDc=5.5, BL=7.5, BLc=7.0, cej=(2.5, 1.0),
                   contact=(0.86, 0.6), tip_x=0.9, m_slope=0.45, d_slope=0.68,
                   edge=0.55, edge_y=-0.2, conv=0.25, fossa=0.25, cing=0.3, n=2.3,
                   roots=[dict(o=(0, 0, 1), d=(0, 0, -1), L=17, taper=0.66, curve=0.05, groove=0.2)])
    # cusps: (x, y, tip height, rx, ry)  mridges: ((x0,y0), (x1,y1), height)
    # grooves: ((x0,y0), (x1,y1), depth)  pits: ((x,y), depth)
    # buc_grooves / lin_grooves: (x, s where the groove ends in a pit, depth)
    # ======================= maxillary premolars =======================
    CL = 8.5
    T['U4'] = dict(name='Maxillary first premolar', he='מלתעה ראשונה עליונה', kind='post',
                   CL=CL, RL=14, MD=7.0, MDc=5.0, BL=9.0, BLc=8.0, cej=(1.0, 0.5), n=2.3, conv=0.18,
                   groove_y=-0.1,
                   cusps=[(-0.3, 2.1, CL, 2.3, 1.9), (0.35, -2.0, CL - 0.9, 2.1, 1.8)],
                   mridges=[((2.55, 1.6), (2.55, -1.6), CL - 1.4), ((-2.55, 1.6), (-2.55, -1.6), CL - 1.3)],
                   grooves=[((2.0, -0.1), (-2.0, -0.1), 0.35), ((2.0, -0.1), (3.6, -0.5), 0.4)],
                   pits=[((1.9, -0.1), 0.25), ((-1.9, -0.1), 0.25)],
                   buc_ridges=[(-0.3, 0.25)],
                   extra_sub=[((3.1, 0.0, 1.4), (0.55, 1.5, 2.6))],          # mesial crown concavity
                   furcation=[((2.5, 0.0), (1, 0), 7.0, 0.35), ((-2.5, 0.0), (-1, 0), 6.0, 0.25)],
                   roots=[dict(o=(0, 1.8, 1), d=(0, 0.13, -1), L=14, a=2.3, b=1.9, curve=0.06, taper=0.55),
                          dict(o=(0, -1.8, 1), d=(0, -0.12, -1), L=13.5, a=2.3, b=1.9, curve=0.04, taper=0.55)],
                   trunk=6.0)
    T['U5'] = dict(name='Maxillary second premolar', he='מלתעה שנייה עליונה', kind='post',
                   CL=CL, RL=14, MD=7.0, MDc=5.0, BL=9.0, BLc=8.0, cej=(1.0, 0.5), n=2.3, conv=0.06,
                   cusps=[(0.0, 2.0, CL, 2.3, 1.9), (0.0, -2.0, CL - 0.3, 2.3, 1.9)],
                   mridges=[((2.55, 1.6), (2.55, -1.6), CL - 1.3), ((-2.55, 1.6), (-2.55, -1.6), CL - 1.3)],
                   grooves=[((1.1, 0.0), (-1.1, 0.0), 0.3),
                            ((1.1, 0.0), (1.9, 1.2), 0.15), ((-1.1, 0.0), (-1.9, 1.2), 0.15)],
                   pits=[((1.5, 0.0), 0.25), ((-1.5, 0.0), 0.25)],
                   buc_ridges=[(0.0, 0.2)],
                   roots=[dict(o=(0, 0, 1), d=(0, 0, -1), L=15, taper=0.58, curve=0.09, groove=0.18)])
    # ======================= mandibular premolars (crowns lean lingually) ====
    CL = 8.5
    T['L4'] = dict(name='Mandibular first premolar', he='מלתעה ראשונה תחתונה', kind='post', lean=0.10,
                   CL=CL, RL=14, MD=7.0, MDc=5.0, BL=7.5, BLc=6.5, cej=(1.0, 0.5), n=2.1, conv=0.35,
                   buc_taper=0.08, lin_taper=0.16, groove_y=-0.9, tri_ridge=0.5,
                   cusps=[(0.1, 0.8, CL, 2.3, 1.9), (0.4, -2.3, CL - 2.5, 1.3, 1.1)],
                   mridges=[((2.5, 0.6), (2.2, -1.9), CL - 2.6), ((-2.5, 0.6), (-2.2, -1.9), CL - 2.4)],
                   grooves=[((1.35, -0.9), (2.3, -2.8), 0.35)],
                   pits=[((1.35, -0.9), 0.55), ((-1.35, -0.9), 0.5)],
                   buc_ridges=[(0.1, 0.25)],
                   roots=[dict(o=(0, 0, 1), d=(0, 0, -1), L=15, taper=0.62, curve=0.07)])
    T['L5'] = dict(name='Mandibular second premolar', he='מלתעה שנייה תחתונה', kind='post', lean=0.08,
                   CL=8.0, RL=14.5, MD=7.0, MDc=5.0, BL=8.0, BLc=7.0, cej=(1.0, 0.5), n=2.4, conv=0.0,
                   cusps=[(0.0, 1.6, 8.0, 2.3, 1.9), (1.4, -2.0, 7.4, 1.6, 1.5), (-1.5, -2.0, 7.0, 1.4, 1.3)],
                   mridges=[((2.6, 1.3), (2.5, -1.8), 6.7), ((-2.6, 1.3), (-2.5, -1.8), 6.5)],
                   grooves=[((1.9, 0.0), (-1.9, 0.0), 0.3), ((0.0, 0.0), (-0.15, -2.9), 0.3)],
                   pits=[((0.0, 0.0), 0.3), ((1.9, 0.0), 0.2), ((-1.9, 0.0), 0.2)],
                   buc_ridges=[(0.0, 0.15)], lin_grooves=[(-0.15, 0.75, 0.2)],
                   roots=[dict(o=(0, 0, 1), d=(0, 0, -1), L=15.5, taper=0.62, curve=0.06)])
    # ======================= maxillary molars =======================
    T['U6'] = dict(name='Maxillary first molar', he='טוחנת ראשונה עליונה', kind='post',
                   CL=7.5, RL=13, MD=10.0, MDc=8.0, BL=11.0, BLc=10.0, cej=(1.0, 0.5), n=2.6,
                   shear=0.15, conv=0.08, groove_y=0.4,
                   cusps=[(2.5, 2.7, 7.3, 2.3, 2.3),     # mesiobuccal
                          (-2.2, 2.8, 7.0, 2.1, 2.1),    # distobuccal
                          (2.0, -2.3, 7.8, 2.8, 2.6),    # mesiopalatal (largest)
                          (-2.7, -2.9, 6.6, 1.9, 1.9)],  # distopalatal (smallest)
                   mridges=[((2.0, -2.3), (-2.2, 2.8), 5.9),                      # oblique ridge
                            ((4.1, 2.4), (3.9, -2.6), 6.1), ((-4.0, 2.4), (-3.7, -2.4), 5.8)],
                   grooves=[((3.3, 0.4), (0.3, 0.6), 0.3), ((0.1, 0.6), (0.2, 4.8), 0.3),
                            ((-0.9, -0.5), (-3.0, -1.6), 0.22), ((-3.0, -1.6), (-2.9, -5.0), 0.25)],
                   pits=[((0.3, 0.6), 0.35), ((-1.7, -0.9), 0.3)],
                   buc_grooves=[(0.1, 0.55, 0.22)], lin_grooves=[(-2.0, 0.6, 0.22)],
                   extra_add=[((2.2, -5.35, 3.9), (1.5, 1.0, 1.7))],           # cusp of Carabelli
                   furcation=[((0.0, 5.0), (0, 1), 4.5, 0.4), ((4.0, -1.0), (1, 0), 4.5, 0.35), ((-4.0, -1.2), (-1, 0), 4.5, 0.3)],
                   roots=[dict(o=(2.0, 2.0, 1), d=(0.14, 0.12, -1), L=12.5, a=1.6, b=2.6, curve=0.12, taper=0.55),   # MB
                          dict(o=(-2.0, 2.0, 1), d=(-0.14, 0.1, -1), L=11.5, a=1.5, b=1.9, curve=-0.02, taper=0.55), # DB
                          dict(o=(0, -2.5, 1), d=(0, -0.24, -1), L=13.5, a=2.6, b=2.1, curve=0.0, taper=0.5)],      # palatal
                   trunk=4.0)
    T['U7'] = dict(name='Maxillary second molar', he='טוחנת שנייה עליונה', kind='post',
                   CL=7.0, RL=12, MD=9.0, MDc=7.0, BL=11.0, BLc=10.0, cej=(1.0, 0.5), n=2.5,
                   shear=0.25, conv=0.12, groove_y=0.4,
                   cusps=[(2.1, 2.7, 6.8, 2.3, 2.3), (-2.1, 2.6, 6.2, 1.9, 1.9),
                          (1.6, -2.3, 7.3, 2.9, 2.7), (-2.7, -2.7, 5.4, 1.4, 1.5)],
                   mridges=[((1.6, -2.3), (-2.1, 2.6), 5.3),
                            ((3.6, 2.4), (3.4, -2.5), 5.6), ((-3.5, 2.0), (-3.3, -2.2), 5.2)],
                   grooves=[((3.0, 0.4), (0.2, 0.6), 0.35), ((0.0, 0.6), (0.1, 4.8), 0.35),
                            ((-1.0, -0.6), (-3.0, -1.5), 0.22)],
                   pits=[((0.3, 0.6), 0.35)],
                   buc_grooves=[(0.0, 0.65, 0.18)],
                   furcation=[((0.0, 5.0), (0, 1), 5.0, 0.35)],
                   roots=[dict(o=(1.6, 2.0, 1), d=(0.05, 0.12, -1), L=11.5, a=1.5, b=2.4, curve=0.15, taper=0.55),
                          dict(o=(-1.8, 1.9, 1), d=(-0.08, 0.1, -1), L=10.5, a=1.4, b=1.8, curve=0.08, taper=0.55),
                          dict(o=(0, -2.4, 1), d=(-0.05, -0.2, -1), L=12.5, a=2.3, b=2.0, curve=0.05, taper=0.5)],
                   trunk=4.5)
    # ======================= mandibular molars =======================
    T['L6'] = dict(name='Mandibular first molar', he='טוחנת ראשונה תחתונה', kind='post', lean=0.06,
                   CL=7.5, RL=14, MD=11.0, MDc=9.0, BL=10.5, BLc=9.0, cej=(1.0, 0.5), n=2.5,
                   conv=0.12, buc_taper=0.17, buc_peak=0.22,
                   cusps=[(3.3, 2.4, 7.1, 2.2, 2.2),     # mesiobuccal
                          (0.0, 2.7, 7.0, 2.1, 2.1),     # distobuccal
                          (-3.5, 1.5, 6.3, 1.6, 1.6),    # distal (smallest)
                          (2.8, -2.6, 7.7, 2.4, 2.3),    # mesiolingual (highest)
                          (-2.2, -2.6, 7.4, 2.3, 2.2)],  # distolingual
                   mridges=[((4.5, 2.0), (4.4, -2.4), 5.9), ((-4.5, 1.4), (-4.3, -2.2), 5.6)],
                   grooves=[((4.0, -0.1), (-4.0, 0.2), 0.35), ((1.6, 0.0), (1.8, 5.0), 0.35),
                            ((-1.7, 0.1), (-2.5, 4.6), 0.35), ((0.3, 0.0), (0.4, -5.0), 0.35)],
                   pits=[((0.3, 0.0), 0.4), ((3.2, 0.0), 0.25), ((-3.0, 0.1), 0.25)],
                   buc_grooves=[(1.7, 0.5, 0.25), (-2.2, 0.7, 0.18)], lin_grooves=[(0.4, 0.65, 0.2)],
                   furcation=[((0.0, 4.5), (0, 1), 3.5, 0.4), ((0.0, -4.5), (0, -1), 3.5, 0.35)],
                   roots=[dict(o=(2.6, 0, 1), d=(0.12, 0, -1), L=14, a=1.9, b=3.8, curve=0.12, taper=0.55, groove=0.22),  # mesial
                          dict(o=(-2.6, 0, 1), d=(-0.16, 0, -1), L=13, a=1.8, b=3.3, curve=0.05, taper=0.55, groove=0.1)],# distal
                   trunk=3.0)
    T['L7'] = dict(name='Mandibular second molar', he='טוחנת שנייה תחתונה', kind='post', lean=0.06,
                   CL=7.0, RL=13, MD=10.5, MDc=8.0, BL=10.0, BLc=9.0, cej=(1.0, 0.5), n=2.7,
                   conv=0.06, buc_taper=0.17, buc_peak=0.22,
                   cusps=[(2.6, 2.3, 6.7, 2.3, 2.2), (-2.6, 2.3, 6.5, 2.3, 2.2),
                          (2.6, -2.4, 7.2, 2.3, 2.2), (-2.6, -2.4, 7.0, 2.3, 2.1)],
                   mridges=[((4.3, 2.0), (4.2, -2.2), 5.5), ((-4.3, 2.0), (-4.2, -2.2), 5.3)],
                   grooves=[((3.8, 0.0), (-3.8, 0.0), 0.35), ((0.0, 0.0), (0.0, 4.8), 0.35),
                            ((0.0, 0.0), (0.0, -4.8), 0.35)],
                   pits=[((0.0, 0.0), 0.4), ((3.0, 0.0), 0.25), ((-3.0, 0.0), 0.25)],
                   buc_grooves=[(0.0, 0.6, 0.2)], lin_grooves=[(0.0, 0.7, 0.15)],
                   furcation=[((0.0, 4.5), (0, 1), 4.5, 0.35), ((0.0, -4.5), (0, -1), 4.5, 0.3)],
                   roots=[dict(o=(2.2, 0, 1), d=(-0.02, 0, -1), L=13, a=1.8, b=3.5, curve=0.12, taper=0.55, groove=0.15),
                          dict(o=(-2.2, 0, 1), d=(-0.14, 0, -1), L=12.5, a=1.7, b=3.1, curve=0.08, taper=0.55)],
                   trunk=4.0)
    return T

# ------------------------------------------------------------------ assembly
def tooth_sdf(P, T):
    sd = anterior_crown(P, T) if T['kind'] == 'ant' else posterior_crown(P, T)
    rs = None
    if T.get('trunk'):
        rs = root(P, (0, 0, 1), (0, 0, -1), T['trunk'] + 3.0, T['MDc'] / 2, T['BLc'] / 2, taper=0.12)
        rs = smax(rs, -(P[..., 2] + T['trunk']), 0.9)    # arched furcation roof
    for R in T['roots']:
        single = len(T['roots']) == 1
        ra, rb = (T['MDc'] / 2, T['BLc'] / 2) if single else (R['a'], R['b'])
        r = root(P, R['o'], R['d'], R['L'] + 1, ra, rb, curve=R.get('curve', 0.0),
                 taper=R.get('taper', 0.6), groove=R.get('groove', 0.0), tri=R.get('tri', 0.0))
        rs = r if rs is None else smin(rs, r, 1.0)
    for (xy, nrm, length, depth) in T.get('furcation', []):   # broad shallow flutes on the trunk
        rad = 1.3
        c = np.asarray(xy, float) + np.asarray(nrm, float) * (rad - depth)
        rs = smax(rs, -ellipsoid(P, (c[0], c[1], -0.4 - length / 2), (rad, rad, length / 2 + 0.6)), 0.8)
    return smin(sd, rs, 0.25)

def build_mesh(T, voxel, faces):
    lo = np.array([-(T['MD'] / 2 + 4.5), -(T['BL'] / 2 + 6.5), -(T['RL'] + 4)])
    hi = np.array([T['MD'] / 2 + 4.5, T['BL'] / 2 + 6.5, T['CL'] + 2])
    axes = [np.arange(l, h + voxel, voxel) for l, h in zip(lo, hi)]
    F = np.empty([len(a) for a in axes], dtype=np.float32)
    X, Y = np.meshgrid(axes[0], axes[1], indexing='ij')
    step = 24
    for k0 in range(0, len(axes[2]), step):              # evaluate in slabs to bound memory
        zs = axes[2][k0:k0 + step]
        P = np.stack(np.broadcast_arrays(X[..., None], Y[..., None], zs[None, None, :]), axis=-1)
        F[:, :, k0:k0 + step] = tooth_sdf(P, T)
    F[0], F[-1], F[:, 0], F[:, -1], F[:, :, 0], F[:, :, -1] = 1, 1, 1, 1, 1, 1
    v, f, _, _ = marching_cubes(F, 0.0, spacing=(voxel,) * 3)
    m = trimesh.Trimesh(v + lo, f[:, ::-1], process=True)
    m = max(m.split(only_watertight=False), key=lambda p: p.area)
    full = m
    if len(m.faces) > faces:
        m = m.simplify_quadric_decimation(face_count=faces)
        m.merge_vertices(); m.update_faces(m.nondegenerate_faces()); m.update_faces(m.unique_faces())
        m.remove_unreferenced_vertices()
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
    trimesh.repair.fix_normals(m)
    if m.volume < 0:
        m.invert()
    return m

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--voxel', type=float, default=0.09)
    ap.add_argument('--faces', type=int, default=30000)
    ap.add_argument('--out', default=os.path.join(os.path.dirname(os.path.abspath(__file__)), 'stl'))
    ap.add_argument('--only', default='')
    ap.add_argument('--sets', action='store_true', help='also write one 14-tooth print plate per jaw')
    a = ap.parse_args()
    cat = catalogue()
    os.makedirs(os.path.join(a.out, 'single'), exist_ok=True)
    base = {}
    for k in [k for k in cat if not a.only or k in a.only.split(',')]:
        m = build_mesh(cat[k], a.voxel, a.faces)
        base[k] = m
        print(f'{k:3s} {cat[k]["name"]:30s} faces={len(m.faces):6d} watertight={m.is_watertight} vol={m.volume:7.1f}mm3',
              flush=True)
    info, meshes = {}, {}
    for n, (k, mirror) in sorted(FDI.items()):
        if k not in base: continue
        m = mirrored(base[k]) if mirror else base[k].copy()
        meshes[n] = m
        fn = f'{n}_{cat[k]["name"].lower().replace(" ", "_")}.stl'
        m.export(os.path.join(a.out, 'single', fn))
        info[n] = dict(file=fn, name=cat[k]['name'], he=cat[k]['he'], side=SIDE_HE[n // 10],
                       roots=len(cat[k]['roots']))
    if a.sets:   # one print plate per jaw: teeth upright in arch order (17..11 | 21..27)
        for jaw, quads in (('maxilla_upper', (1, 2)), ('mandible_lower', (4, 3))):
            order = [10 * quads[0] + i for i in range(7, 0, -1)] + [10 * quads[1] + i for i in range(1, 8)]
            if not all(n in meshes for n in order): continue
            plate, x = [], 0.0
            for idx, n in enumerate(order):
                m = meshes[n].copy(); b = m.bounds
                if idx == 7: x = 0.0
                m.apply_translation([x - b[0][0], (idx >= 7) * 24.0 - (b[0][1] + b[1][1]) / 2, -b[0][2]])
                x += (b[1][0] - b[0][0]) + 4.0
                plate.append(m)
            trimesh.util.concatenate(plate).export(os.path.join(a.out, f'set_{jaw}_14_teeth.stl'))
    with open(os.path.join(a.out, 'index.json'), 'w', encoding='utf-8') as fh:
        json.dump(info, fh, ensure_ascii=False, indent=1)

if __name__ == '__main__':
    main()
