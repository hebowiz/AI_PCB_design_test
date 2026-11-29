"""Read-only via/track contact audit using KiCad copper polygons.

Derived from the user supplied pcb_review_supplement prototype (2026-11-29).
Every touching branch is checked, including branches hidden by a centred one.
No connectivity/DRC verdict is inferred from a missing centred endpoint.
"""
import argparse
import collections
import hashlib
import json
import math
import sys
from pathlib import Path

VERSION = '0.2.0'


def validate_board(board, k):
    if board.GetCopperLayerCount() != 2:
        raise ValueError('Only two copper layers supported; scan incomplete')
    for t in board.GetTracks():
        if isinstance(t, k.PCB_ARC):
            raise ValueError('Arc tracks unsupported; scan incomplete')
        if isinstance(t, k.PCB_VIA):
            if t.GetViaType() != k.VIATYPE_THROUGH:
                raise ValueError('Only circular through vias supported')
            if t.Padstack().Mode()!=0 or t.Padstack().UnconnectedLayerMode()!=0:
                raise ValueError('Specialized or removed-annulus via padstack unsupported')
            if t.GetWidth(k.F_Cu) != t.GetWidth(k.B_Cu):
                raise ValueError('Layer-dependent via padstack unsupported')
            if not 0 < t.GetDrillValue() < t.GetWidth(k.F_Cu):
                raise ValueError('Invalid via drill/diameter')
        elif t.GetLayer() not in (k.F_Cu, k.B_Cu) or t.GetWidth() <= 0:
            raise ValueError('Unsupported track layer/width')


def polygon_set(s, k, warnings=None, label=""):
    from shapely import make_valid
    from shapely.validation import explain_validity
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    def ring(r):
        return [(k.ToMM(r.CPoint(i).x), k.ToMM(r.CPoint(i).y)) for i in range(r.PointCount())]
    polygons = [Polygon(ring(s.COutline(i)), [ring(s.CHole(i,j)) for j in range(s.HoleCount(i))]) for i in range(s.OutlineCount())]
    result=[]
    for p in polygons:
        if not p.is_valid:
            if warnings is not None:warnings.append({'object':label,'reason':explain_validity(p),'action':'make_valid on analysis geometry only'})
            p=make_valid(p)
        result.append(p)
    return unary_union(result)


def load_geometry(path):
    import pcbnew as k
    from shapely.geometry import Point
    board = k.LoadBoard(str(path))
    if board is None:
        raise ValueError('KiCad could not load board')
    validate_board(board, k)
    layers = {k.F_Cu:'F.Cu', k.B_Cu:'B.Cu'}
    warnings=[]
    xy = lambda p: (k.ToMM(p.x), k.ToMM(p.y))
    def shape(obj, layer):
        s = k.SHAPE_POLY_SET()
        obj.TransformShapeToPolygon(s, layer, 0, k.FromMM(.001), k.ERROR_OUTSIDE)
        return polygon_set(s, k, warnings, obj.m_Uuid.AsString())
    tracks, vias, pads, zones = [], [], [], []
    for t in board.GetTracks():
        row = {'uuid': t.m_Uuid.AsString(), 'net':t.GetNetname()}
        if isinstance(t,k.PCB_VIA):
            at = xy(t.GetPosition())
            via = {**row, 'at':at, 'diameter':k.ToMM(t.GetWidth(k.F_Cu)), 'drill':k.ToMM(t.GetDrillValue()), 'g':{}}
            for layer,name in layers.items():
                # Subtract the physical drill. Do not treat drill-only overlap as annular copper.
                via['g'][name] = shape(t,layer).difference(Point(at).buffer(via['drill']/2,quad_segs=128))
            vias.append(via)
        else:
            tracks.append({**row,'a':xy(t.GetStart()),'b':xy(t.GetEnd()),'width':k.ToMM(t.GetWidth()),'layer':layers[t.GetLayer()],'g':shape(t,t.GetLayer())})
    all_pads = list(board.GetPads())
    for p in all_pads:
        for layer,name in layers.items():
            if p.IsOnLayer(layer):
                pads.append({'uuid':p.m_Uuid.AsString(),'pin':p.GetParentFootprint().GetReference()+'.'+p.GetNumber(),'net':p.GetNetname(),'at':xy(p.GetPosition()),'layer':name,'g':shape(p,layer)})
    for z in board.Zones():
        if z.GetIsRuleArea():
            continue
        for layer,name in layers.items():
            if z.IsOnLayer(layer):
                zones.append({'uuid':z.m_Uuid.AsString(),'net':z.GetNetname(),'layer':name,'g':polygon_set(z.GetFilledPolysList(layer),k,warnings,z.m_Uuid.AsString())})
    return tracks,vias,pads,zones,{'polygon_repairs':warnings,'kicad':k.Version(),'footprints':len(list(board.GetFootprints())),'pads':len(all_pads),'zones':len(list(board.Zones())),'layers':list(layers.values()),'nets':sorted({t['net'] for t in tracks}|{p['net'] for p in pads})}


def audit_geometry(tracks, vias, pads, zones, tolerance=.005, include_gnd=True):
    from shapely.geometry import Point, LineString
    if not math.isfinite(tolerance) or tolerance <= 0:
        raise ValueError('tolerance must be positive and finite')
    coverage, candidates = [], []
    for v in vias:
        for layer,annulus in v['g'].items():
            row = {'via_uuid':v['uuid'],'net':v['net'],'layer':layer,'via_center_mm':v['at'],'contacts':[]}
            if not v['net'] or (not include_gnd and v['net'].upper()=='GND'):
                row['status']='excluded_net'; coverage.append(row); continue
            for t in tracks:
                if t['net']!=v['net'] or t['layer']!=layer:
                    continue
                area = annulus.intersection(t['g']).area
                if area <= 1e-10:
                    continue
                line = LineString([t['a'],t['b']]); center=Point(v['at'])
                end=min((t['a'],t['b']),key=lambda q:math.dist(q,v['at']))
                d=math.dist(end,v['at']); offset=line.distance(center)
                relation='center_endpoint' if d<=tolerance else 'center_through_segment' if offset<=tolerance else 'offset_branch'
                row['contacts'].append({'track_uuid':t['uuid'],'end_mm':end,'endpoint_offset_mm':d,'centerline_offset_mm':offset,'relation':relation,'copper_overlap_mm2':area})
            row['pad_contacts']=[{'uuid':p['uuid'],'pin':p['pin']} for p in pads if p['net']==v['net'] and p['layer']==layer and p['g'].intersection(annulus).area>1e-10]
            row['zone_contacts']=[z['uuid'] for z in zones if z['net']==v['net'] and z['layer']==layer and z['g'].intersection(annulus).area>1e-10]
            # Follow only unbranched endpoint joints local to this via. Include
            # tiny final segments wholly inside the drill: they still express a
            # CAD centre endpoint, although they add no annular copper by themselves.
            local=[t for t in tracks if t['net']==v['net'] and t['layer']==layer]
            lines={t['uuid']:LineString([t['a'],t['b']]) for t in local}
            routes={t['uuid']:[t['uuid']] for t in local if lines[t['uuid']].distance(Point(v['at']))<=tolerance}
            changed=True
            while changed:
                changed=False
                for t in local:
                    if t['uuid'] in routes:continue
                    for q in (t['a'],t['b']):
                        if math.dist(q,v['at'])>v.get('diameter',.6)/2+t['width']/2+tolerance:continue
                        touching=[u for u in local if lines[u['uuid']].distance(Point(q))<=tolerance]
                        if len(touching)!=2:continue
                        other=next(u for u in touching if u['uuid']!=t['uuid'])
                        if other['uuid'] in routes and min(math.dist(q,other['a']),math.dist(q,other['b']))<=tolerance:
                            routes[t['uuid']]=[t['uuid']]+routes[other['uuid']];changed=True;break
            for c in row['contacts']:
                c['center_path_track_uuids']=routes.get(c['track_uuid'],[])
                c['contact_role']='serial_approach_to_center' if c['relation']=='offset_branch' and c['center_path_track_uuids'] else c['relation']
            offsets=[c for c in row['contacts'] if c['relation']=='offset_branch']
            row['status']='offset_branch_candidate' if offsets else 'centered_track_contact' if row['contacts'] else 'pad_or_zone_contact' if row['pad_contacts'] or row['zone_contacts'] else 'no_local_contact_not_disconnect_verdict'
            coverage.append(row)
            for c in offsets:
                candidates.append({**row,'contacts':row['contacts'],'offending_contact':c,'classification':'判定保留','reason':'実銅箔は接触するが、この枝の中心線はビア中心へ達しない。接続不良と図形上のずれを区別して確認する。','exception_approved':False})
    counts=collections.Counter(r['status'] for r in coverage)
    return {'summary':{'tracks':len(tracks),'vias':len(vias),'via_layer_pairs':len(coverage),'status_counts':dict(counts),'candidate_branches':len(candidates),'serial_approach_candidates':sum(r['offending_contact']['contact_role']=='serial_approach_to_center' for r in candidates),'candidate_layer_pairs':len({(r['via_uuid'],r['layer']) for r in candidates}),'candidate_unique_vias':len({r['via_uuid'] for r in candidates})},'candidates':candidates,'coverage':coverage}


def run(board, tolerance=.005, include_gnd=True):
    import shapely
    raw=board.read_bytes()
    tracks,vias,pads,zones,inventory=load_geometry(board)
    result=audit_geometry(tracks,vias,pads,zones,tolerance,include_gnd)
    result.update(schema_version=2,tool_version=VERSION,execution_status='completed',board_sha256=hashlib.sha256(raw).hexdigest(),inventory=inventory,
        method={'endpoint_tolerance_mm':tolerance,'include_gnd':include_gnd,'contact_model':'KiCad layer copper polygons, 0.001mm outer approximation; via drill subtracted; positive-area contact. Each branch evaluated independently.','scope':'two-layer straight tracks and circular through vias; saved zones, no refill','limits':'Polygon approximation near tangency. Local pad/zone contact is not proof of global connectivity. No electrical pass/fail inferred.','shapely':shapely.__version__})
    if raw!=board.read_bytes():
        raise ValueError('Input changed during scan')
    return result


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--board',type=Path,required=True)
    ap.add_argument('--out',type=Path,required=True)
    ap.add_argument('--packages',type=Path)
    ap.add_argument('--tolerance-mm',type=float,default=.005)
    ap.add_argument('--exclude-gnd',action='store_true')
    a=ap.parse_args()
    if a.packages:sys.path.insert(0,str(a.packages))
    if a.out.resolve()==a.board.resolve() or a.out.suffix.lower()!='.json':
        ap.error('Output must be a separate JSON file')
    try:
        result=run(a.board,a.tolerance_mm,not a.exclude_gnd)
    except Exception as e:
        result={'execution_status':'failed','tool_version':VERSION,'error':str(e)}
    a.out.parent.mkdir(parents=True,exist_ok=True)
    a.out.write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
    print(json.dumps(result.get('summary',result),ensure_ascii=False))
    return 0 if result['execution_status']=='completed' else 2


if __name__=='__main__':
    raise SystemExit(main())
