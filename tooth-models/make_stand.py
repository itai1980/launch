#!/usr/bin/env python3
"""
Numbered arch stand ("typodont base") for the printed teeth.

For each jaw a horseshoe base is built with 14 anatomical sockets (the vertical
"insertion shadow" of every root, enlarged by a clearance, so each tooth can be
lifted out and put back), arranged in the natural arch order, with the FDI number
raised next to every socket and the jaw name on the base plate.

The stand is in the same real-size millimetres as the teeth: scale the stand and the
teeth by the SAME percentage in the slicer.

Usage:  python3 make_stand.py [--voxel 0.15] [--clearance 0.25]
"""
import argparse, os
import numpy as np
import trimesh
from PIL import Image, ImageDraw, ImageFont
from scipy import ndimage
from skimage.measure import marching_cubes
import generate_teeth as G

GAP = 0.7            # mm between neighbouring crowns
GUM = 0.8            # facial CEJ sits this far above the stand top
INNER, OUTER = 7.5, 10.5   # band extends this far lingually / buccally from the arch line
LABEL_W = OUTER - 2.6      # where the numbers sit (buccal strip)
PLATE = 3.5          # thickness of the base plate that closes the horseshoe
TEXT_H = 0.8         # height of the raised text

def arch_curve(half_len, ratio):
    """Parabolic arch from the midline (s=0) backwards, scaled to arc length half_len.
    Returns arc-length samples s, points (X>=0 side), unit tangents (pointing away from
    the midline) and outward normals."""
    u = np.linspace(0, 1, 4000)
    W = 1.0
    X = W * u; Y = -ratio * W * u ** 2
    seg = np.hypot(np.diff(X), np.diff(Y)); L = seg.sum()
    k = half_len / L
    X, Y = X * k, Y * k
    s = np.concatenate([[0], np.cumsum(seg * k)])
    tx, ty = np.gradient(X), np.gradient(Y)
    nrm = np.hypot(tx, ty); tx, ty = tx / nrm, ty / nrm
    nx, ny = -ty, tx                    # rotate +90: points outwards (away from arch interior)
    if ny[0] < 0: nx, ny = -nx, -ny
    return s, np.stack([X, Y], 1), np.stack([tx, ty], 1), np.stack([nx, ny], 1)

def layout(jaw):
    cat = G.catalogue()
    keys = [('U' if jaw == 'upper' else 'L') + str(i) for i in range(1, 8)]
    widths = [cat[k]['MD'] for k in keys]
    half = GAP / 2 + sum(w + GAP for w in widths)
    s, pts, tan, nor = arch_curve(half, 1.55 if jaw == 'upper' else 1.4)
    quads = (2, 1) if jaw == 'upper' else (4, 3)   # (X<0 side: unmirrored frame, X>0 side: mirrored)
    teeth, acc = [], GAP / 2
    for k, w in zip(keys, widths):
        sc = acc + w / 2; acc += w + GAP
        i = np.searchsorted(s, sc)
        c, t, n = pts[i], tan[i], nor[i]
        for side, q in ((-1, quads[0]), (1, quads[1])):
            m = np.array([side, 1.0])
            teeth.append(dict(key=k, fdi=10 * q + int(k[1]), c=c * m, mes=-t * m, buc=n * m, s=sc, T=cat[k]))
    return teeth, s, pts, tan, nor, half

def band_coords(XY, s, pts, tan, nor, s_end):
    """Arch coordinates (along, across) of points: across>0 = buccal side."""
    from scipy.spatial import cKDTree
    both_p = np.concatenate([pts, pts * [-1, 1]]); both_t = np.concatenate([tan, tan * [-1, 1]])
    both_n = np.concatenate([nor, nor * [-1, 1]]); both_s = np.concatenate([s, s])
    keep = both_s <= s_end
    both_p, both_t, both_n, both_s = both_p[keep], both_t[keep], both_n[keep], both_s[keep]
    _, idx = cKDTree(both_p).query(XY)
    d = XY - both_p[idx]
    along = both_s[idx] + np.einsum('ij,ij->i', d, both_t[idx])
    across = np.einsum('ij,ij->i', d, both_n[idx])
    return along, across

def text_sdf(labels, x0, y1, px, shape):
    """2-D signed distance (mm) of rasterised labels. labels: (text, (X,Y), up_vector, cap_height)."""
    H, W = shape
    img = Image.new('L', (W, H), 0)
    for text, (X, Y), up, cap in labels:
        size = int(round(cap / px / 0.73))
        font = ImageFont.truetype('DejaVuSans-Bold.ttf', size)
        bb = font.getbbox(text)
        tw, th = bb[2] - bb[0], bb[3] - bb[1]
        tile = Image.new('L', (tw + 8, th + 8), 0)
        ImageDraw.Draw(tile).text((4 - bb[0], 4 - bb[1]), text, fill=255, font=font)
        r = (up[1], -up[0])                                  # reading direction
        ang = np.degrees(np.arctan2(r[1], r[0]))
        tile = tile.rotate(ang, resample=Image.BICUBIC, expand=True)
        cx, cy = (X - x0) / px, (y1 - Y) / px
        img.paste(tile, (int(cx - tile.width / 2), int(cy - tile.height / 2)), tile)
    m = np.asarray(img) > 127
    inside = ndimage.distance_transform_edt(m)
    outside = ndimage.distance_transform_edt(~m)
    return (outside - inside) * px                            # rows: Y descending

def build(jaw, voxel, clearance, faces):
    teeth, s, pts, tan, nor, half = layout(jaw)
    s_end = half + 3.0
    apex = min(-(t['T']['RL'] + 5) for t in teeth)
    for t in teeth:
        apex = min(apex, min(-(r['L']) for r in t['T']['roots']) + GUM)
    z_bot = apex - 2.2
    z_top = 0.0
    # grid
    ext = np.concatenate([pts, pts * [-1, 1]])
    xmax = np.abs(ext[:, 0]).max() + OUTER + 2
    ymin, ymax = pts[-1][1] - 6, OUTER + 2
    xs = np.arange(-xmax, xmax + voxel, voxel)
    ys = np.arange(ymin, ymax + voxel, voxel)
    zs = np.arange(z_bot - 1.5, z_top + TEXT_H + 1.5, voxel)
    XX, YY = np.meshgrid(xs, ys, indexing='ij')
    along, across = band_coords(np.stack([XX.ravel(), YY.ravel()], 1), s, pts, tan, nor, s_end)
    along = along.reshape(XX.shape); across = across.reshape(XX.shape)
    y_back = pts[-1][1] - 2.5         # straight back edge behind the 2nd molars
    back = y_back - YY
    band2 = G.smax(np.maximum(across - OUTER, -INNER - across), back, 1.0)
    plate2 = G.smax(across - OUTER, back, 1.0)
    # labels (FDI numbers in the buccal strip, jaw name on the plate)
    labels = []
    for t in teeth:
        i = np.searchsorted(s, t['s'])
        side = np.sign(t['c'][0])
        p = pts[i] * [side, 1]; n = nor[i] * [side, 1]
        pos = p + n * LABEL_W
        labels.append((str(t['fdi']), tuple(pos), tuple(-n), 2.6))
    cy = y_back * 0.55
    labels.append(('UPPER' if jaw == 'upper' else 'LOWER', (0.0, cy + 3.2), (0.0, 1.0), 4.0))
    labels.append(('MAXILLA' if jaw == 'upper' else 'MANDIBLE', (0.0, cy - 3.2), (0.0, 1.0), 3.0))
    px = 0.04
    tx0, ty1 = xs[0], ys[-1]
    TW, TH = int((xs[-1] - xs[0]) / px) + 2, int((ys[-1] - ys[0]) / px) + 2
    tsd = text_sdf(labels, tx0, ty1, px, (TH, TW))
    rows = (ty1 - YY) / px; cols = (XX - tx0) / px
    text2 = ndimage.map_coordinates(tsd, [rows.ravel(), cols.ravel()], order=1, mode='nearest').reshape(XX.shape)
    on_plate = (across < -INNER - 0.5)
    # sockets: upward insertion shadow of every root, enlarged by the clearance
    sock = np.full((len(xs), len(ys), len(zs)), 100.0, np.float32)
    for t in teeth:
        T = t['T']; r = max(T['MD'], T['BL']) / 2 + 5.0
        ix = np.where(np.abs(xs - t['c'][0]) < r)[0]; iy = np.where(np.abs(ys - t['c'][1]) < r)[0]
        iz = np.where(zs <= z_top + 0.5)[0]
        Xs, Ys, Zs = np.meshgrid(xs[ix], ys[iy], zs[iz], indexing='ij')
        dX, dY = Xs - t['c'][0], Ys - t['c'][1]
        L = np.stack([dX * t['mes'][0] + dY * t['mes'][1], dX * t['buc'][0] + dY * t['buc'][1], Zs - GUM], -1)
        F = G.tooth_sdf(L, T).astype(np.float32)
        F = np.minimum.accumulate(F[:, :, ::-1], axis=2)[:, :, ::-1]   # shadow upwards
        sub = sock[np.ix_(ix, iy, iz)]
        sock[np.ix_(ix, iy, iz)] = np.minimum(sub, F - clearance)
    # assemble the solid slab by slab
    Fall = np.empty((len(xs), len(ys), len(zs)), np.float32)
    for kz, z in enumerate(zs):
        body = G.smax(band2, np.maximum(z - z_top, z_bot - z), 0.8)
        plate = G.smax(plate2, np.maximum(z - (z_bot + PLATE), z_bot - z), 0.8)
        solid = np.minimum(body, plate)
        zt_band, zt_plate = z_top, z_bot + PLATE
        txt_band = np.maximum(text2, np.abs(z - (zt_band + TEXT_H / 2 - 0.2)) - (TEXT_H / 2 + 0.2))
        txt_plate = np.maximum(text2, np.abs(z - (zt_plate + TEXT_H / 2 - 0.2)) - (TEXT_H / 2 + 0.2))
        txt = np.where(on_plate, txt_plate, txt_band)
        solid = np.minimum(solid, txt)
        solid = G.smax(solid, -sock[:, :, kz], 0.15)
        Fall[:, :, kz] = solid
    Fall[0], Fall[-1], Fall[:, 0], Fall[:, -1], Fall[:, :, 0], Fall[:, :, -1] = 1, 1, 1, 1, 1, 1
    v, f, _, _ = marching_cubes(Fall, 0.0013, spacing=(voxel,) * 3)   # off-grid level avoids degenerate cells
    m = trimesh.Trimesh(v + [xs[0], ys[0], zs[0]], f[:, ::-1], process=True)
    m = max(m.split(only_watertight=False), key=lambda p: p.volume if p.is_watertight else p.area)
    if len(m.faces) > faces:
        d = m.simplify_quadric_decimation(face_count=faces)
        d.merge_vertices(); d.update_faces(d.nondegenerate_faces()); d.update_faces(d.unique_faces())
        d.remove_unreferenced_vertices()
        if d.is_watertight: m = d
    trimesh.repair.fix_normals(m)
    if m.volume < 0: m.invert()
    m.apply_translation([0, 0, -m.bounds[0][2]])            # stand on the bed
    return m, teeth, -z_bot

def assembled_teeth(teeth, lift, base):
    """Teeth placed in their sockets (for previews only)."""
    out = []
    for t in teeth:
        m = base[t['key']].copy()
        M = np.eye(4)
        M[:3, 0] = [t['mes'][0], t['mes'][1], 0]
        M[:3, 1] = [t['buc'][0], t['buc'][1], 0]
        M[:3, 3] = [t['c'][0], t['c'][1], GUM + lift]
        m.apply_transform(M)          # trimesh fixes the winding of mirrored placements
        out.append(m)
    return out

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--voxel', type=float, default=0.15)
    ap.add_argument('--clearance', type=float, default=0.25)
    ap.add_argument('--faces', type=int, default=300000)
    ap.add_argument('--out', default=os.path.join(os.path.dirname(os.path.abspath(__file__)), 'stl'))
    a = ap.parse_args()
    for jaw in ('upper', 'lower'):
        m, teeth, lift = build(jaw, a.voxel, a.clearance, a.faces)
        fn = os.path.join(a.out, f'stand_{jaw}_{"maxilla" if jaw == "upper" else "mandible"}_numbered.stl')
        m.export(fn)
        print(fn, 'faces', len(m.faces), 'watertight', m.is_watertight, 'size mm', m.extents.round(1), flush=True)

if __name__ == '__main__':
    main()
