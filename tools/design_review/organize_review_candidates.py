"""Group existing findings without discarding detections or assigning user approval.

Reuses audit_via_center geometry and existing embedded inspection images.
Decisions are hash-bound analyst input, not a new automatic defect detector.
"""
import argparse
import collections
import hashlib
import html
import json
import re
from pathlib import Path

VERSION = '0.1.0'


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def geometry_facts(board, rows):
    from audit_via_center import load_geometry
    from shapely.geometry import Point
    from shapely.ops import unary_union
    tracks, vias, pads, zones, inventory = load_geometry(board)
    facts = {}
    for row in rows:
        pt = Point(row['at'])
        net, layer = row['net'], row['layer']
        same = [p for p in pads if p['net'] == net and p['layer'] == layer]
        near = sorted(same, key=lambda p: p['g'].distance(pt))[:2]
        fact = {'nearest_same_pads': [{'pin': p['pin'], 'distance_mm': round(p['g'].distance(pt), 6)} for p in near]}
        if row['kind'] == 'N':
            fact['incident_same_track_uuids'] = [t['uuid'] for t in tracks if t['net'] == net and t['layer'] == layer and t['g'].distance(pt) < .003]
        if row['kind'] == 'ST':
            own = set(row['source']['uuids'])
            cover = unary_union([p['g'] for p in same] +
                                [z['g'] for z in zones if z['net'] == net and z['layer'] == layer] +
                                [v['g'][layer] for v in vias if v['net'] == net])
            others = [t for t in tracks if t['net'] == net and t['layer'] == layer and t['uuid'] not in own and t['g'].buffer(.002).covers(pt)]
            fact.update(endpoint_in_pad_zone_via=cover.buffer(.002).covers(pt),
                        endpoint_other_track_uuids=[t['uuid'] for t in others], tolerance_mm=.002)
        facts[row['id']] = fact
    return facts, inventory


def apply_decisions(data, decisions, facts):
    if decisions['source_sha256'] != data['board_sha256']:
        raise ValueError('Decision/CAD hash mismatch')
    rows = data['classification']['records']
    ids = {x['id'] for x in rows}
    if len(ids) != len(rows) or set(decisions['assignments']) != ids:
        raise ValueError('Every candidate needs exactly one group assignment')
    groups = {g['id']: dict(g, candidate_ids=[]) for g in decisions['groups']}
    if len(groups) != len(decisions['groups']):
        raise ValueError('Duplicate group ID')
    if set(decisions.get('overrides', {})) - ids:
        raise ValueError('Unknown override ID')
    before = collections.Counter(x.get('prior_assessment', x)['class'] for x in rows)
    for x in rows:
        group = decisions['assignments'][x['id']]
        if group not in groups:
            raise ValueError('Unknown group ' + group)
        x.setdefault('prior_assessment', {k: x[k] for k in ('class', 'reason', 'recommended', 'assessment_source')})
        x['triage_group'] = group
        x['evidence']['triage_geometry'] = facts[x['id']]
        override = decisions.get('overrides', {}).get(x['id'])
        if override:
            if override['class'] not in ('要修正', '合理的な例外', '誤検出', '判定保留') or not override.get('reason'):
                raise ValueError('Invalid assessment')
            x.update({k: override[k] for k in ('class', 'reason', 'recommended') if k in override})
            x['assessment_source'] = 'analyst triage with CAD evidence'
        # Never promote an analyst exception into human approval.
        if x.get('exception_approved'):
            raise ValueError('Unexpected approved exception; explicit preservation needed')
        x['work_owner'] = 'Codex'
        groups[group]['candidate_ids'].append(x['id'])
    for g in groups.values():
        rr = [x for x in rows if x['id'] in g['candidate_ids']]
        g['counts'] = dict(collections.Counter(x['class'] for x in rr))
        g['networks'] = sorted({x['net'] for x in rr})
        g['bounds_mm'] = [min(x['at'][0] for x in rr), min(x['at'][1] for x in rr), max(x['at'][0] for x in rr), max(x['at'][1] for x in rr)]
    data['classification']['counts'] = {k: dict(collections.Counter(x['class'] for x in rows if x['kind'] == k)) for k in sorted({x['kind'] for x in rows})}
    data['classification']['network_plans_prior_to_triage'] = data['classification'].pop('network_plans', data['classification'].get('network_plans_prior_to_triage', []))
    data['classification']['classification_status'] = 'Analyst triage only. Grouped repair proposals and unapproved exceptions; no PCB changes or user verdict.'
    data['candidate_triage'] = {'tool_version': VERSION, 'before_counts': dict(before), 'after_counts': dict(collections.Counter(x['class'] for x in rows)), 'groups': list(groups.values()), 'decisions': decisions, 'cad_modified': False, 'user_approval': 'not_requested_yet', 'coverage': decisions['coverage']}
    return data


def render(data, previous):
    images = {}
    for block in re.findall(r'<article\b.*?</article>', previous, re.S):
        key = re.search(r'id="([^"]+)"', block)
        pic = re.search(r'src="(data:image/png;base64,[^"]+)"', block)
        if key and pic:
            images[key.group(1)] = pic.group(1)
    rows = data['classification']['records']
    if set(images) != {x['id'] for x in rows}:
        raise ValueError('Candidate images incomplete or stale IDs')
    esc = lambda value: html.escape(str(value), quote=True)
    out = ['''<!doctype html><html lang="ja"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>A-2 候補の整理と対応案</title><style>
body{font:16px system-ui;max-width:1250px;margin:auto;padding:20px;background:#f5f6f8;color:#17202a}h1{font-size:26px}h2{font-size:22px}p,li{line-height:1.65}section,article{background:white;padding:18px;border:1px solid #cbd2da;border-radius:8px;margin:16px 0}section{border-left:6px solid #376c9c}summary{cursor:pointer;padding:12px;background:#edf3f9}a{color:#075ca8}table{border-collapse:collapse;width:100%}th,td{padding:9px;border:1px solid #ccd3db;text-align:left}img{max-width:100%;height:auto}article img{width:480px}.reps{display:flex;flex-wrap:wrap;gap:12px}.reps a{width:min(46%,480px)}pre{white-space:pre-wrap;overflow-wrap:anywhere;font-size:12px}.toolbar{background:white;padding:12px;position:sticky;top:0;z-index:2}input,select,button{font:inherit;padding:8px;max-width:95%}.badge{font-weight:bold;color:#7a4500}article:target{outline:3px solid #d88516}.detail-grid{display:grid;grid-template-columns:minmax(240px,480px) 1fr;gap:16px}@media(max-width:700px){.detail-grid{display:block}.reps a{width:100%}}
</style><h1>A-2 検出候補の整理と対応案</h1><p>PCB変更なし。候補__TOTAL__表示を__GROUPS__個の対応範囲・方針・除外保管欄に整理しました。個別候補を一件ずつ承認いただく形式にはしません。残る調査はCodexが担当し、ユーザーには方針と修正後のCADを確認いただきます。</p>''']
    triage = data['candidate_triage']
    out.append('<p>対象CAD <code>' + esc(data['source_commit']) + '</code>。判定は分析上の提案であり、レビュー台帳のOK／保留を変更しません。</p><table><tr><th>分類</th><th>整理前</th><th>整理後</th></tr>')
    for c in ('要修正', '合理的な例外', '誤検出', '判定保留'):
        out.append(f'<tr><td>{esc(c)}</td><td>{triage["before_counts"].get(c,0)}</td><td>{triage["after_counts"].get(c,0)}</td></tr>')
    out.append('</table><p>件数は検出表示の数です。同じ箇所の別検査・表裏表示を含み、不良件数や修正済み件数ではありません。「合理的な例外」は未承認の維持案です。</p><div class="toolbar"><input id="q" placeholder="候補ID・ネット・部品を検索"><button onclick="search()">詳細を検索</button><button onclick="clearSearch()">方針一覧へ戻す</button><span id="hits"></span></div>')
    for g in triage['groups']:
        out.append(f'<section id="{g["id"]}"><h2>{g["id"]} {esc(g["title"])}</h2><p class="badge">{esc(g["disposition"])}</p><p>{esc(g["reason"])}</p><p><b>対応案：</b>{esc(g["plan"])}</p><p><b>保護条件・影響：</b>{esc(g["constraints"])}</p><p><b>完了条件：</b>{esc(g["completion"])}</p><p><b>人間への確認：</b>{esc(g["human_decision"])}</p><p>{len(g["candidate_ids"])}表示／{esc(g["counts"])}／関連レビュー {esc(g["reviews"])}</p><div class="reps">')
        for cid in g['representatives']:
            if cid not in g['candidate_ids']:
                raise ValueError('Representative not in its group')
            out.append(f'<a href="#{cid}"><img loading="lazy" src="{images[cid]}" alt="{cid} 代表箇所"><br>{cid} の根拠へ</a>')
        out.append('</div><details class="members"><summary>個別の根拠・座標・候補IDを見る（通常は閉じたままで構いません）</summary>')
        for x in rows:
            if x['triage_group'] != g['id']:
                continue
            text = ' '.join([x['id'], x['net'], *x['near_pins'], x['reason']])
            out.append(f'<article id="{x["id"]}" data-search="{esc(text)}"><h3>{x["id"]} {esc(x["net"])} — {x["class"]}</h3><div class="detail-grid"><img loading="lazy" src="{images[x["id"]]}" alt="{esc(x["id"])} CAD拡大"><div><p>{x["layer"]} / {esc(x["at"])} mm<br>近傍 {esc(", ".join(x["near_pins"]))}</p><p>{esc(x["reason"])}</p><p><b>対応：</b>{esc(x["recommended"])}</p><p>後続調査担当：Codex。修正未実施、例外未承認。</p></div></div><details><summary>測定値・元の評価・UUID</summary><pre>{esc(json.dumps({"evidence":x["evidence"],"prior":x["prior_assessment"]},ensure_ascii=False,indent=2))}</pre></details></article>')
        out.append('</details></section>')
    out.append('<section><h2>照合範囲と残る調査</h2><p>' + esc(triage['coverage']) + '</p><p>全候補・原検査データ・担当評価はmetrics.jsonに保持。基板の再充填・保存、ERC／DRCの再実行は行っていません。</p></section>')
    out.append('''<script>
function reveal(){const id=decodeURIComponent(location.hash.slice(1)), e=document.getElementById(id);if(!e)return;let p=e.parentElement;while(p){if(p.tagName==='DETAILS')p.open=true;p=p.parentElement}e.style.display='';setTimeout(()=>e.scrollIntoView({block:'center'}),50)}
function search(){let q=document.getElementById('q').value.trim().toLowerCase(),n=0;document.querySelectorAll('article').forEach(e=>{let yes=!q||e.dataset.search.toLowerCase().includes(q);e.style.display=yes?'':'none';if(yes)n++});document.querySelectorAll('.members').forEach(d=>d.open=!!q);document.getElementById('hits').textContent=q?n+' 表示':''}
function clearSearch(){document.getElementById('q').value='';search();history.replaceState(null,'',location.pathname);scrollTo(0,0)}
window.addEventListener('hashchange',reveal);document.getElementById('q').addEventListener('keydown',e=>{if(e.key==='Enter')search()});reveal();
</script></html>''')
    return ''.join(out).replace('__TOTAL__', str(len(rows))).replace('__GROUPS__', str(len(triage['groups'])))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ('board', 'metrics', 'inspection', 'decisions', 'out'):
        p.add_argument('--' + name, type=Path, required=True)
    a = p.parse_args()
    data = json.loads(a.metrics.read_text(encoding='utf-8'))
    decisions = json.loads(a.decisions.read_text(encoding='utf-8'))
    if digest(a.board) != data['board_sha256']:
        raise ValueError('Metrics/CAD hash mismatch')
    facts, inventory = geometry_facts(a.board, data['classification']['records'])
    data = apply_decisions(data, decisions, facts)
    data['candidate_triage']['geometry_inventory'] = inventory
    page = render(data, a.inspection.read_text(encoding='utf-8'))
    assert digest(a.board) == data['board_sha256']
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / 'metrics.json').write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    (a.out / 'inspection.html').write_text(page, encoding='utf-8')
    print(json.dumps({k: data['candidate_triage'][k] for k in ('before_counts', 'after_counts')}, ensure_ascii=False))


if __name__ == '__main__':
    main()
