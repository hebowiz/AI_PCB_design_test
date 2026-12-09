"""Read-only long-edge bridge screening, including saved zone fill.

Requires KiCad Python and Shapely. Reports candidates, never a design approval.
Only aligned, elongated same-net SMD pad pairs within the specified pitch are
screened. All other shapes are explicitly counted outside the screening scope.
"""
import argparse
import hashlib
import json
import math
import sys
from pathlib import Path

VERSION = '0.1.0'


def polygons(g):
    if g.is_empty:
        return []
    if g.geom_type == 'Polygon':
        return [g]
    return [p for child in getattr(g, 'geoms', []) for p in polygons(child)]


def crosses_gap(copper, window, side_a, side_b, tolerance=1e-5):
    """A bridge must touch both facing long edges within their overlap."""
    return any(p.area > tolerance**2 and p.distance(side_a) <= tolerance
               and p.distance(side_b) <= tolerance
               for p in polygons(copper.intersection(window)))


def audit(board, max_pitch=.8):
    import pcbnew as k
    from shapely.geometry import Polygon, LineString
    from shapely.ops import unary_union
    xy = lambda p: (k.ToMM(p.x), k.ToMM(p.y))

    def shape(s):
        def ring(r): return [xy(r.CPoint(i)) for i in range(r.PointCount())]
        return unary_union([Polygon(ring(s.COutline(i)),
                                    [ring(s.CHole(i,j)) for j in range(s.HoleCount(i))]).buffer(0)
                            for i in range(s.OutlineCount())])

    def item_shape(item, layer):
        s = k.SHAPE_POLY_SET()
        item.TransformShapeToPolygon(s, layer, 0, k.FromMM(.001), k.ERROR_OUTSIDE)
        return shape(s)

    cache = {}
    def copper(net, layer):
        key = net, layer
        if key not in cache:
            zones = [shape(z.GetFilledPolysList(layer)) for z in board.Zones()
                     if not z.GetIsRuleArea() and z.GetNetname() == net and z.IsOnLayer(layer)]
            tracks = [item_shape(t, layer) for t in board.GetTracks()
                      if t.GetNetname() == net and t.IsOnLayer(layer)]
            cache[key] = unary_union(zones), unary_union(zones + tracks)
        return cache[key]

    records, outside = [], 0
    for f in board.GetFootprints():
        pads = list(f.Pads())
        for i,p in enumerate(pads):
            for q in pads[i+1:]:
                a,c = xy(p.GetPosition()), xy(q.GetPosition())
                if not p.GetNetname() or p.GetNetname() != q.GetNetname() or math.dist(a,c) > max_pitch:
                    continue
                sx,sy = xy(p.GetSize()); tx,ty = xy(q.GetSize())
                angle = -math.radians(p.GetOrientationDegrees()) + (math.pi/2 if sy > sx else 0)
                other = -math.radians(q.GetOrientationDegrees()) + (math.pi/2 if ty > tx else 0)
                u = math.cos(angle), math.sin(angle); v = -u[1], u[0]
                if (p.GetAttribute() != k.PAD_ATTRIB_SMD or q.GetAttribute() != k.PAD_ATTRIB_SMD
                    or p.GetShape() not in (k.PAD_SHAPE_RECT, k.PAD_SHAPE_ROUNDRECT)
                    or q.GetShape() not in (k.PAD_SHAPE_RECT, k.PAD_SHAPE_ROUNDRECT)
                    or max(sx,sy) <= 1.2*min(sx,sy) or max(tx,ty) <= 1.2*min(tx,ty)
                    or abs(math.sin(angle-other)) > 1e-6
                    or abs((a[0]-c[0])*u[0]+(a[1]-c[1])*u[1]) > .01):
                    outside += 1
                    continue
                for layer in (k.F_Cu,k.B_Cu):
                    if not (p.IsOnLayer(layer) and q.IsOnLayer(layer)): continue
                    def bounds(item):
                        pts = [pt for poly in polygons(item_shape(item,layer)) for pt in poly.exterior.coords]
                        along = [x*u[0]+y*u[1] for x,y in pts]
                        across = [x*v[0]+y*v[1] for x,y in pts]
                        return min(along), max(along), min(across), max(across)
                    x,y = sorted([bounds(p),bounds(q)], key=lambda r:r[2])
                    lo,hi = max(x[0],y[0])+.001, min(x[1],y[1])-.001
                    left,right = x[3],y[2]
                    if hi <= lo or right <= left:
                        outside += 1
                        continue
                    point = lambda s,t:(s*u[0]+t*v[0],s*u[1]+t*v[1])
                    corners = [point(lo,left),point(hi,left),point(hi,right),point(lo,right)]
                    window = Polygon(corners)
                    side_a = LineString(corners[:2]); side_b = LineString(corners[2:])
                    zones,combined = copper(p.GetNetname(),layer)
                    records.append({'pads':[f.GetReference()+'.'+p.GetNumber(), f.GetReference()+'.'+q.GetNumber()],
                                    'net':p.GetNetname(),'layer':board.GetLayerName(layer),'pitch_mm':math.dist(a,c),
                                    'window':corners,'gap_mm':right-left,
                                    'zone_bridge':crosses_gap(zones,window,side_a,side_b),
                                    'copper_bridge':crosses_gap(combined,window,side_a,side_b),
                                    'copper_in_gap_mm2':combined.intersection(window).area})
    return {'version':VERSION,'max_pitch_mm':max_pitch,'polygon_error_mm':.001,
            'scope':'Aligned elongated same-net SMD pads; full facing long-edge overlap; saved zones and tracks/vias, no refill',
            'outside_scope_pairs':outside,'scanned_pairs':len(records),
            'bridge_candidates':sum(r['copper_bridge'] for r in records),'records':records,
            'limitations':['Not an electrical connectivity or thermal-spoke quality test',
                           'Other pitches/shapes, offset rows and different-net pairs are outside this screening scope']}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--board',type=Path,required=True); p.add_argument('--out',type=Path,required=True)
    p.add_argument('--packages',type=Path,required=True); p.add_argument('--max-pitch',type=float,default=.8)
    a=p.parse_args(); sys.path.insert(0,str(a.packages))
    import pcbnew
    digest=hashlib.sha256(a.board.read_bytes()).hexdigest()
    result=audit(pcbnew.LoadBoard(str(a.board)),a.max_pitch)
    result.update(board_sha256=digest,input_unchanged=digest==hashlib.sha256(a.board.read_bytes()).hexdigest())
    if not result['input_unchanged']: raise RuntimeError('Input changed during read-only audit')
    a.out.parent.mkdir(parents=True,exist_ok=True)
    a.out.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({k:result[k] for k in ['scanned_pairs','bridge_candidates','outside_scope_pairs']}))


if __name__ == '__main__': main()
