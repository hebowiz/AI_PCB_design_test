"""Rank all terminal pairs using the existing route audit's noded segments.

Unlike the legacy collapsed graph, include centre-to-contact pad/via distances.
This is a 2D routing model, not a current-flow solver. Saved zones are not edges.
"""
import itertools
import math
import networkx as nx


def terminal_paths(net, graph, contacts, pads, vias, total_length):
    g=graph.copy()
    pos={n:n[1:] for n in g}
    bypad={p['uuid']:p for p in pads}; byvia={v['uuid']:v for v in vias}

    def link(a,b,kind):
        weight=math.dist(pos[a],pos[b])
        data={'length':weight,'uuids':set(),'kind':kind}
        if not g.has_edge(a,b) or g[a][b]['length']>weight:g.add_edge(a,b,**data)

    def terminal(n,layer):
        if n[0] not in ('pad','via'):return n
        obj=bypad[n[1]] if n[0]=='pad' else byvia[n[1]]
        q=(n[0],n[1],layer);pos[q]=obj['at'] if n[0]=='pad' else obj['a']
        g.add_node(q)
        return q

    for a,b in contacts:
        # Contacts emitted by audit_route_geometry: one terminal plus a track,
        # or two same-layer track nodes. No inferred through-air connections.
        layer=b[0] if isinstance(b[0],int) else a[0]
        aa,bb=terminal(a,layer),terminal(b,layer)
        pos.setdefault(aa,aa[1:]);pos.setdefault(bb,bb[1:])
        link(aa,bb,'terminal_contact' if aa[0] in ('via','pad') else 'finite_width_contact')
    terminal_nodes={}
    for p in pads:
        n=('pin',p['uuid']);pos[n]=p['at'];g.add_node(n);terminal_nodes[n]=p
        for layer in p['layers']:
            q=terminal(('pad',p['uuid']),layer);link(n,q,'pad_copper')
    for v in vias:
        ns=[n for n in list(g) if n[0]=='via' and n[1]==v['uuid']]
        for a,b in itertools.combinations(ns,2):link(a,b,'via_layer_change')
    rows=[]
    for a,b in itertools.combinations(terminal_nodes,2):
        pa,pb=terminal_nodes[a],terminal_nodes[b]
        dx,dy=abs(pos[a][0]-pos[b][0]),abs(pos[a][1]-pos[b][1])
        direct=math.hypot(dx,dy); lower=max(dx,dy)+(math.sqrt(2)-1)*min(dx,dy)
        row={'net':net,'pins':[pa['pin'],pb['pin']],'pad_uuids':[pa['uuid'],pb['uuid']],'direct_mm':direct,'octile_45_lower_bound_mm':lower,'net_total_track_mm':total_length,'status':'no_track_path_zone_not_modelled','assessment':'判定保留'}
        if nx.has_path(g,a,b):
            path=nx.shortest_path(g,a,b,weight='length');edges=[g[u][v] for u,v in zip(path,path[1:])]
            length=sum(e['length'] for e in edges)
            row.update(status='computed',shortest_model_mm=length,ratio=length/direct if direct>1e-9 else None,excess_mm=length-direct,excess_45_mm=length-lower,
                track_portion_mm=sum(e['length'] for e in edges if 'kind' not in e),
                terminal_and_contact_portion_mm=sum(e['length'] for e in edges if 'kind' in e),
                layer_changes=sum(e.get('kind')=='via_layer_change' for e in edges),
                uuids=sorted(set().union(*(e['uuids'] for e in edges))),
                points=[pos[n] for n in path],
                legacy_threshold_candidate=direct>0 and length/direct>1.8 and length-direct>3)
        rows.append(row)
    return rows
