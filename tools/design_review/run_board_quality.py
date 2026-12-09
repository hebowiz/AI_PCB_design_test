"""Compose existing read-only board audits into fixed metrics and inspection files.

Run with KiCad Python. Intermediate files go to --scratch, never the CAD folder.
Completion means the scanners ran, not that the board passed a review.
"""
import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

VERSION='0.2.0'


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def read(path):return json.loads(path.read_text(encoding='utf-8'))
def write(path,obj):path.write_text(json.dumps(obj,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    for name in ('board','out','scratch','packages'):ap.add_argument('--'+name,type=Path,required=True)
    ap.add_argument('--source-commit',required=True)
    ap.add_argument('--assessments',type=Path)
    a=ap.parse_args()
    if a.out.resolve()==a.scratch.resolve() or a.out.resolve()==a.board.parent.resolve():
        ap.error('Use separate scratch/output directories; do not output into CAD directory')
    a.out.mkdir(parents=True,exist_ok=True);a.scratch.mkdir(parents=True,exist_ok=True)
    source=None;tools=Path(__file__).resolve().parent
    result={'schema_version':2,'execution_status':'running','source_commit':a.source_commit,'board_sha256':source,'tool_version':VERSION,'tools':{},'checks':{},'unscanned':['Electrical ERC/DRC not run by this geometry command','Field/current distribution, electromagnetic/thermal/manufacturing characteristics','Arc tracks, more than two copper layers, non-through/special via stacks unsupported'], 'user_judgment':'not_assigned'}
    for name in ('via_center','routes','copper','pad_bridges','classification','erc','drc'):
        result['checks'][name]={'execution_status':'not_run','reason':'Not executed in this run'}
    for p in tools.glob('*.py'):result['tools'][p.name]=sha(p)
    commands=[('via_center','audit_via_center.py',['--board',str(a.board),'--out',str(a.scratch/'via.json'),'--packages',str(a.packages)]),
              ('routes','audit_route_geometry.py',[str(a.board),str(a.scratch/'routes'),a.source_commit,'--packages',str(a.packages)]),
              ('copper','analyze_copper_style.py',['--board',str(a.board),'--out',str(a.scratch/'style'),'--packages',str(a.packages)]),
              ('pad_bridges','audit_pad_bridges.py',['--board',str(a.board),'--out',str(a.scratch/'pad_bridges.json'),'--packages',str(a.packages)])]
    def execute(name,script,args):
        # KiCad embedded Python may ignore PYTHONPATH. Insert dependencies explicitly.
        cmd=[sys.executable,'-X','utf8','-c',"import sys,runpy; sys.path.insert(0,sys.argv.pop(1)); p=sys.argv[1]; sys.path.insert(0,str(__import__('pathlib').Path(p).parent)); sys.argv=sys.argv[1:]; runpy.run_path(p,run_name='__main__')",str(a.packages),str(tools/script),*args]
        p=subprocess.run(cmd,encoding='utf-8',errors='replace',capture_output=True)
        result['checks'][name]={'execution_status':'completed' if p.returncode==0 else 'failed','returncode':p.returncode,'command':cmd,'stdout':p.stdout,'stderr':p.stderr}
        if p.returncode:raise RuntimeError(name+' failed')
    try:
        source=sha(a.board);result['board_sha256']=source
        for name,script,args in commands:execute(name,script,args)
        via=read(a.scratch/'via.json');style=read(a.scratch/'style/metrics.json')
        routes={p.stem:read(p) for p in (a.scratch/'routes').glob('*.json')}
        if via['board_sha256']!=source or style['board_sha256']!=source or routes['summary']['source_sha256']!=source:raise ValueError('Input hash mismatch')
        bridges=read(a.scratch/'pad_bridges.json')
        if bridges['board_sha256']!=source:raise ValueError('Pad bridge input hash mismatch')
        result.update(inventory=via['inventory'],via_center=via,routes=routes,copper=style,pad_bridges=bridges)
        combined={**style,'route_geometry_details':routes}
        extra=[]
        for i,r in enumerate(via['candidates'],1):
            c=r['offending_contact']
            extra.append({'id':f'VC{i:03}','kind':'VC','net':r['net'],'layer':r['layer'],'at':r['via_center_mm'],'uuids':[c['track_uuid']], 'reason':r['reason'],'evidence':r})
        for i,r in enumerate([r for r in via['coverage'] if any(c['relation']=='center_through_segment' for c in r.get('contacts',[]))],1):
            extra.append({'id':f'CP{i:03}','kind':'CP','net':r['net'],'layer':r['layer'],'at':r['via_center_mm'],'uuids':[c['track_uuid'] for c in r['contacts']], 'reason':'中心を通る線分は端点一致がなくても接続する。中心外の別枝はVCで独立評価。','evidence':r})
        # Show each leaf UUID set once, retaining both directed graph records.
        groups={}
        for r in routes['open_leaf_candidates']:groups.setdefault((r['net'],tuple(r['uuids'])),[]).append(r)
        tracks={t['uuid']:t for t in routes['geometry']['tracks']}
        for i,rs in enumerate(groups.values(),1):
            r=rs[0];layers=sorted({tracks[u]['layer'] for u in r['uuids']})
            for layer in layers:
                extra.append({'id':f'ST{i:03}-{layer}','kind':'ST','net':r['net'],'layer':{0:'F.Cu',2:'B.Cu'}[layer],'at':r['end'],'uuids':r['uuids'],'reason':'配線グラフの端部候補。ゾーン・パッド・他層への実銅箔接触を照合するまで未配線／不要スタブとは判定しない。','evidence':{'directed_records':rs}})
        # All pairs are retained in metrics; drawings sample twenty non-GND networks.
        seen=set()
        for r in routes['terminal_paths']['pairs']:
            if r['net']=='GND' or r['status']!='computed' or r['net'] in seen or len(seen)>=20:continue
            seen.add(r['net']);pts=r['points'];bounds=[min(p[0] for p in pts),min(p[1] for p in pts),max(p[0] for p in pts),max(p[1] for p in pts)]
            for layer in sorted({tracks[u]['layer'] for u in r['uuids']}):
                extra.append({'id':f'RT{len(seen):03}-{layer}','kind':'RT','net':r['net'],'layer':{0:'F.Cu',2:'B.Cu'}[layer],'at':[(bounds[0]+bounds[2])/2,(bounds[1]+bounds[3])/2],'bounds':bounds,'uuids':r['uuids'],'reason':'端子対経路モデルと直線／45度下限を比較する。比率だけでは不良判定せず障害物・帰路・保護条件を確認。','evidence':r})
        combined['supplement_records']=extra
        write(a.scratch/'combined.json',combined)
        args=['--board',str(a.board),'--metrics',str(a.scratch/'combined.json'),'--out',str(a.scratch/'classified'),'--packages',str(a.packages),'--conservative']
        if a.assessments:args+=['--assessments',str(a.assessments)]
        execute('classification','classify_copper_candidates.py',args)
        result['classification']=read(a.scratch/'classified/classification.json')
        # Link reviewed classifications back to raw candidates where identities match.
        def identity(item):return json.dumps(item,ensure_ascii=False,sort_keys=True)
        reviewed={}
        for record in result['classification']['records']:
            for item in [record['source'],record['evidence'],*record['evidence'].get('directed_records',[])]:
                reviewed[identity(item)]={'class':record['class'],'reason':record['reason'],'image':'inspection.html#'+record['id'],'exception_approved':False}
        for i,item in enumerate(result['via_center']['candidates'],1):
            record=next(r for r in result['classification']['records'] if r['id']==f'VC{i:03}')
            item['classification']=record['class'];item['reason']=record['reason']
        # Keep a judgement/reason on every raw candidate, including rows not pictured.
        candidate_arrays={
            'copper':['branches','turns','pseudo_right_angles','back_layer_excursions','acute_copper','narrow_ground','ground_no_terminal_islands'],
            'routes':['turns_ge90','cycles','open_leaf_candidates','detours','duplicate_overlap','pad_near','pad_corridors','usb5v_thin_segments']}
        for family,names in candidate_arrays.items():
            for name in names:
                for item in result[family][name]:
                    item.setdefault('assessment',reviewed.get(identity(item),{'class':'判定保留','reason':'自動抽出候補。個別の画像照合結果はclassification.recordsを参照。未照合分を省略しない。','exception_approved':False}))
        result['inventory']['unrouted_nets'] = sorted(set(result['inventory']['nets'])-{n['net'] for n in routes['nets']})
        result['checks']['erc']={'execution_status':'not_run','reason':'Read-only geometry integration; not an electrical review'}
        result['checks']['drc']={'execution_status':'not_run','reason':'Read-only geometry integration; prior DRC must not be relabelled as current execution'}
        import html
        page=(a.scratch/'classified/inspection.html').read_text(encoding='utf-8')
        rows=''.join('<tr><td>'+html.escape('/'.join(r['pads']))+'</td><td>'+html.escape(r['net'])+'</td><td>'+html.escape(r['layer'])+'</td><td>'+str(r['zone_bridge'])+'</td><td>'+str(r['copper_bridge'])+'</td></tr>' for r in bridges['records'])
        page=page.replace('<header>','<header><details><summary>隣接パッド長辺間の銅箔橋絡: '+str(bridges['bridge_candidates'])+'候補 / '+str(bridges['scanned_pairs'])+'組</summary><p>保存済み充填と配線を検査。trueは形状上の橋絡候補で、人間の判定ではありません。対象外 '+str(bridges['outside_scope_pairs'])+'組。</p><table><tr><th>端子</th><th>ネット</th><th>層</th><th>ゾーン</th><th>全銅箔</th></tr>'+rows+'</table></details>',1)
        page=page.replace('<header>', '<header><p>設計 '+html.escape(a.source_commit)+'<br>PCB SHA256 '+source+'<br>検査候補の照合。基板合格・製造承認ではありません。</p>',1)
        (a.out/'inspection.html').write_text(page,encoding='utf-8')
        result['coverage']={
            'pad_bridges':{'population':bridges['scanned_pairs'],'outside_scope_pairs':bridges['outside_scope_pairs'],'scope':bridges['scope'],'limitations':bridges['limitations']},
            'via_center':{'population':via['summary']['via_layer_pairs'],'unit':'via-layer pairs','all_branches_checked':True},
            'route_graph':{'population':routes['summary']['nets_with_tracks'],'unit':'nets with tracks','zone_edges_modelled':False},
            'terminal_paths':{'population':len(routes['terminal_paths']['pairs']),'unit':'same-net terminal pairs in routed nets','all_pairs_including_below_threshold':True,'image_sampling':'largest excess pair of twenty non-GND nets; all metrics retained'},
            'copper':{'population':{'tracks':style['summary']['tracks'],'pads':via['inventory']['pads'],'vias':style['summary']['vias'],'saved_zone_layer_records':len(style['zone_thermal_settings'])},'scope':'F.Cu/B.Cu, saved fill; corners and thermal morphology are candidates'},
            'classification':{'scope':'heuristic proposals kept separately; unreviewed items explicitly 判定保留','candidate_data':'complete scanner arrays in copper/routes/via_center; inspection records link a representative or each screened candidate'}}
        result['execution_status']='completed'
    except Exception as e:
        result['execution_status']='failed';result['error']=str(e)
        # Never leave an old successful gallery next to a failed current scan.
        (a.out/'inspection.html').write_text('<!doctype html><meta charset="utf-8"><p>検査未完了。metrics.jsonの実行結果を確認してください。</p>',encoding='utf-8')
    try:result['input_unchanged']=source is not None and sha(a.board)==source
    except OSError:result['input_unchanged']=False
    if not result['input_unchanged']:result['execution_status']='failed'
    write(a.out/'metrics.json',result)
    print(json.dumps({'status':result['execution_status'],'checks':{k:v['execution_status'] for k,v in result['checks'].items()}},ensure_ascii=False))
    return 0 if result['execution_status']=='completed' else 2


if __name__=='__main__':raise SystemExit(main())
