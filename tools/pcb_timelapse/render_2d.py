"""Read-only KiCad/Pillow backend. Invoked by cli.py using KiCad's Python.

The polygon conversion follows tools/design_review/render_pcb_comparison.py;
that CLI is deliberately neither imported nor modified. Native KiCad polygon
conversion also covers arc tracks, rotated/custom pads and stroke text.
"""
import argparse
import json
import sys
from pathlib import Path


def render(snapshot, output, profile, origin):
    import pcbnew as k
    import PIL
    from PIL import Image, ImageChops, ImageDraw

    board = k.LoadBoard(str(snapshot))
    if board is None:
        raise ValueError("KiCad could not load snapshot")
    width, height = profile['size']
    aa = profile['antialias']
    size = (width * aa, height * aa)
    bounds = profile['bounds_mm']
    scale = min(size[0] / (bounds[2] - bounds[0]), size[1] / (bounds[3] - bounds[1]))
    center = ((bounds[0] + bounds[2]) / 2, (bounds[1] + bounds[3]) / 2)
    edges = [s for s in board.GetDrawings() if s.GetLayer() == k.Edge_Cuts]
    edges += [s for f in board.GetFootprints() for s in f.GraphicalItems()
              if s.GetLayer() == k.Edge_Cuts]
    anchor = list(origin)
    if profile['normalization'] == 'outline' and edges:
        # KiCad's bbox includes stroke thickness. Remove the outer half-stroke
        # to anchor the mechanical outline, not its drawing pen width.
        minx = min(s.GetBoundingBox().GetX() + s.GetWidth() // 2 for s in edges)
        miny = min(s.GetBoundingBox().GetY() + s.GetWidth() // 2 for s in edges)
        anchor = [k.ToMM(minx), k.ToMM(miny)]
    elif profile['normalization'] == 'none':
        anchor = [0, 0]
    anchor_iu = [k.FromMM(v) for v in anchor]

    def pixel(p):
        result = ((k.ToMM(p.x - anchor_iu[0]) - center[0]) * scale + size[0] / 2,
                  (k.ToMM(p.y - anchor_iu[1]) - center[1]) * scale + size[1] / 2)
        if not (0 <= result[0] < size[0] and 0 <= result[1] < size[1]):
            stats['content_outside_frame'] = True
        return result

    image = Image.new('RGB', size, tuple(profile['colors']['background']))
    stats = {'kicad': k.Version(), 'pillow': PIL.__version__, 'python': sys.version,
             'anchor_mm': anchor, 'outline_present': bool(edges),
             'footprints': len(list(board.GetFootprints())), 'tracks': len(list(board.GetTracks())),
             'zones': len(list(board.Zones())), 'unfilled_zone_layers': 0,
             'content_outside_frame': False}

    def polygon_mask(mask, polys):
        # Union each polygon mask. Holes must not erase previously drawn copper.
        for index in range(polys.OutlineCount()):
            ring = polys.COutline(index)
            pts = [pixel(ring.CPoint(i)) for i in range(ring.PointCount())]
            if len(pts) < 3:
                continue
            if not polys.HoleCount(index):
                ImageDraw.Draw(mask).polygon(pts, fill=255)
                continue
            import math
            box = (max(0, math.floor(min(p[0] for p in pts))),
                   max(0, math.floor(min(p[1] for p in pts))),
                   min(size[0], math.ceil(max(p[0] for p in pts)) + 1),
                   min(size[1], math.ceil(max(p[1] for p in pts)) + 1))
            if box[2] <= box[0] or box[3] <= box[1]:
                continue
            local = Image.new('L', (box[2] - box[0], box[3] - box[1]))
            draw = ImageDraw.Draw(local)
            shift = lambda p: (p[0] - box[0], p[1] - box[1])
            draw.polygon([shift(p) for p in pts], fill=255)
            for hole in range(polys.HoleCount(index)):
                ring = polys.CHole(index, hole)
                draw.polygon([shift(pixel(ring.CPoint(i))) for i in range(ring.PointCount())], fill=0)
            mask.paste(ImageChops.lighter(mask.crop(box), local), box)

    def shape(mask, item, layer, text=False, hole=False):
        poly = k.SHAPE_POLY_SET()
        if hole:
            item.TransformHoleToPolygon(poly, 0, k.FromMM(.005), k.ERROR_INSIDE)
        elif text:
            item.TransformTextToPolySet(poly, 0, k.FromMM(.005), k.ERROR_OUTSIDE)
        else:
            item.TransformShapeToPolygon(poly, layer, 0, k.FromMM(.005), k.ERROR_OUTSIDE)
        polygon_mask(mask, poly)

    def composite(mask, color_key):
        nonlocal image
        color = profile['colors'][color_key]
        opacity = color[3] if len(color) == 4 else 255
        if opacity != 255:
            mask = mask.point(lambda x: round(x * opacity / 255))
        image.paste(tuple(color[:3]), (0, 0), mask)

    footprints = list(board.GetFootprints())
    tracks = list(board.GetTracks())
    drawings = list(board.GetDrawings())
    for layer_name in profile['layers']:
        layer = board.GetLayerID(layer_name)
        if layer_name in ('B.Cu', 'F.Cu'):
            mask = Image.new('L', size)
            for zone in board.Zones():
                if not zone.GetIsRuleArea() and zone.IsOnLayer(layer):
                    poly = zone.GetFilledPolysList(layer)
                    if not poly.OutlineCount():
                        stats['unfilled_zone_layers'] += 1
                    polygon_mask(mask, poly)
            composite(mask, layer_name + '.zone')
            mask = Image.new('L', size)
            for item in tracks:
                if item.IsOnLayer(layer):
                    shape(mask, item, layer)
            for footprint in footprints:
                for pad in footprint.Pads():
                    if pad.IsOnLayer(layer):
                        shape(mask, pad, layer)
            for item in drawings:
                if item.GetLayer() == layer:
                    shape(mask, item, layer, isinstance(item, k.PCB_TEXT))
            for footprint in footprints:
                for item in footprint.GraphicalItems():
                    if item.GetLayer() == layer:
                        shape(mask, item, layer, isinstance(item, k.PCB_TEXT))
            composite(mask, layer_name)
        else:
            mask = Image.new('L', size)
            for item in drawings + [s for f in footprints for s in f.GraphicalItems()]:
                if item.GetLayer() != layer:
                    continue
                is_text = isinstance(item, k.PCB_TEXT)
                if is_text and item.GetText() in ('${REFERENCE}', '${VALUE}'):
                    continue
                shape(mask, item, layer, is_text)
            composite(mask, layer_name)
    mask = Image.new('L', size)
    for footprint in footprints:
        for pad in footprint.Pads():
            shape(mask, pad, k.F_Cu, hole=True)
    for track in tracks:
        if isinstance(track, k.PCB_VIA):
            point = pixel(track.GetPosition())
            radius = k.ToMM(track.GetDrillValue()) * scale / 2
            ImageDraw.Draw(mask).ellipse((point[0]-radius, point[1]-radius,
                                         point[0]+radius, point[1]+radius), fill=255)
    composite(mask, 'background')
    mask = Image.new('L', size)
    for footprint in footprints:
        shape(mask, footprint.Reference(), footprint.Reference().GetLayer(), text=True)
    composite(mask, 'references')
    image.resize((width, height), Image.Resampling.LANCZOS).save(output, format='PNG')
    stats['pixels_per_mm'] = scale / aa
    return stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--snapshot', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--profile', type=Path, required=True)
    parser.add_argument('--origin', type=float, nargs=2, default=[0, 0])
    parser.add_argument('--packages', action='append', default=[])
    args = parser.parse_args()
    for path in reversed(args.packages):
        sys.path.insert(0, path)
    result = render(args.snapshot, args.output,
                    json.loads(args.profile.read_text(encoding='utf-8')), args.origin)
    print(json.dumps(result))


if __name__ == '__main__':
    main()
