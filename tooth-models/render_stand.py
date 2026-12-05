#!/usr/bin/env python3
"""Preview of a numbered stand with the teeth placed in their sockets.
Usage: python3 render_stand.py upper|lower out.png"""
import sys, os, glob
import numpy as np, trimesh
from PIL import Image
import make_stand as MS, render_preview as RP

def main(jaw, out):
    here = os.path.dirname(os.path.abspath(__file__))
    stand = trimesh.load(glob.glob(os.path.join(here, 'stl', f'stand_{jaw}_*.stl'))[0])
    stand = stand.simplify_quadric_decimation(face_count=120000)
    teeth, *_ = MS.layout(jaw)
    base = {}
    for k in {t['key'] for t in teeth}:
        n = (20 if k[0] == 'U' else 40) + int(k[1])            # unmirrored frame (quadrants 2 / 4)
        m = trimesh.load(glob.glob(os.path.join(here, 'stl', 'single', f'{n}_*.stl'))[0])
        base[k] = m.simplify_quadric_decimation(face_count=8000)
    parts = [stand] + MS.assembled_teeth(teeth, stand.bounds[1][2] - MS.TEXT_H, base)
    scene = trimesh.util.concatenate(parts)
    tiles = []
    for R in (np.eye(3), RP.rot('x', -55), RP.rot('x', -55) @ RP.rot('z', 180)):
        v = scene.vertices @ R.T
        W, H = 1000, 760
        ppm = min(W / (np.ptp(v[:, 0]) + 6), H / (np.ptp(v[:, 1]) + 6))
        img = RP.raster(scene, R, ppm, W, H, (v[:, 0].min() + v[:, 0].max()) / 2, (v[:, 1].min() + v[:, 1].max()) / 2)
        o = np.full((H, W, 3), 255.0); msk = img >= 0
        o[msk] = np.clip(np.outer(np.minimum(img[msk], 1.15), RP.BASE), 0, 255)
        tiles.append(Image.fromarray(o.astype(np.uint8)))
    canvas = Image.new('RGB', (1000 * len(tiles), 760), 'white')
    for i, t in enumerate(tiles): canvas.paste(t, (1000 * i, 0))
    canvas.save(out); print(out)

if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2])
