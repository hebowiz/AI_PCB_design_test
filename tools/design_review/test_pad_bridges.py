import os
import unittest
from shapely.geometry import box, LineString
from shapely.ops import unary_union
from audit_pad_bridges import crosses_gap, audit


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.window=box(0,0,2,.2)
        self.a=LineString([(0,0),(2,0)])
        self.b=LineString([(0,.2),(2,.2)])

    def check(self,g):
        return crosses_gap(g,self.window,self.a,self.b)

    def test_zone_or_track_crossing_anywhere_along_edge(self):
        self.assertTrue(self.check(box(1.8,-1,1.9,1)))

    def test_middle_copper_without_bridge_is_not_positive(self):
        self.assertFalse(self.check(box(.9,.05,1.1,.15)))

    def test_separate_thermal_tips_do_not_bridge(self):
        self.assertFalse(self.check(unary_union([box(.9,-1,1.1,.07),box(.9,.13,1.1,1)])))

    def test_short_edge_return_outside_window_is_not_direct_bridge(self):
        self.assertFalse(self.check(box(2.1,-1,2.4,1)))

    @unittest.skipUnless(os.environ.get('PAD_BRIDGE_FIXTURE'), 'A-2 e110bff fixture not specified')
    def test_saved_zone_regression_and_segment_mutation(self):
        import pcbnew as k
        b=k.LoadBoard(os.environ['PAD_BRIDGE_FIXTURE'])
        found=audit(b)
        pairs={tuple(r['pads']) for r in found['records'] if r['zone_bridge']}
        self.assertEqual(pairs,{('U1.'+str(a),'U1.'+str(c)) for a,c in [(9,10),(10,11),(22,23),(35,36),(41,42),(47,48)]})
        removed=list(b.Zones())
        for z in removed:b.Remove(z)
        self.assertEqual(audit(b)['bridge_candidates'],0)
        f=next(f for f in b.GetFootprints() if f.GetReference()=='U1')
        ps={p.GetNumber():p for p in f.Pads()}
        t=k.PCB_TRACK(b);t.SetLayer(k.F_Cu);t.SetNet(ps['9'].GetNet())
        t.SetWidth(k.FromMM(.2));t.SetStart(ps['9'].GetPosition());t.SetEnd(ps['10'].GetPosition());b.Add(t)
        self.assertEqual(audit(b)['bridge_candidates'],1)


if __name__ == '__main__':unittest.main()
