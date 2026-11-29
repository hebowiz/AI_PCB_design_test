import unittest
import networkx as nx
from route_paths import terminal_paths


def pad(uid,at):return {'uuid':uid,'pin':uid,'at':at,'layers':[0]}


class PathTests(unittest.TestCase):
    def test_below_threshold_and_branch_total_distinguished(self):
        g=nx.Graph()
        g.add_edge((0,0,0),(0,1,0),length=1,uuids={'a'},layer=0)
        g.add_edge((0,1,0),(0,2,0),length=1,uuids={'b'},layer=0)
        g.add_edge((0,1,0),(0,1,3),length=3,uuids={'branch'},layer=0)
        r=terminal_paths('S',g,[(('pad','A'),(0,0,0)),(('pad','B'),(0,2,0))],[pad('A',(0,0)),pad('B',(2,0))],[],5)[0]
        self.assertEqual(r['shortest_model_mm'],2)
        self.assertEqual(r['net_total_track_mm'],5)
        self.assertFalse(r['legacy_threshold_candidate'])

    def test_pad_distance_not_lost_and_disconnected_retained(self):
        g=nx.Graph();g.add_edge((0,1,0),(0,3,0),length=2,uuids={'t'},layer=0)
        r=terminal_paths('S',g,[(('pad','A'),(0,1,0)),(('pad','B'),(0,3,0))],[pad('A',(0,0)),pad('B',(4,0)),pad('C',(8,0))],[],2)
        self.assertEqual(len(r),3)
        self.assertEqual(r[0]['shortest_model_mm'],4)
        self.assertEqual(r[0]['terminal_and_contact_portion_mm'],2)
        self.assertEqual(r[1]['status'],'no_track_path_zone_not_modelled')

    def test_via_layer_changes(self):
        g=nx.Graph();g.add_edge((0,0,0),(0,1,0),length=1,uuids={'f'},layer=0)
        g.add_edge((2,1,0),(2,2,0),length=1,uuids={'b'},layer=2)
        a=pad('A',(0,0));b=pad('B',(2,0));b['layers']=[2]
        r=terminal_paths('S',g,[(('pad','A'),(0,0,0)),(('pad','B'),(2,2,0)),(('via','V'),(0,1,0)),(('via','V'),(2,1,0))],[a,b],[{'uuid':'V','a':(1,0)}],2)[0]
        self.assertEqual(r['layer_changes'],1)
        self.assertEqual(r['shortest_model_mm'],2)


if __name__=='__main__':unittest.main()
