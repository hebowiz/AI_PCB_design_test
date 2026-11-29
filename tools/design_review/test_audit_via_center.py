"""Regression tests for finite-copper contacts and independent branch screening."""
import math
import unittest
from shapely.geometry import Point, LineString, box
from audit_via_center import audit_geometry, validate_board


def via(net='S'):
    ring=Point(10,10).buffer(.3,quad_segs=128).difference(Point(10,10).buffer(.15,quad_segs=128))
    return {'uuid':'v','net':net,'at':(10,10),'g':{'F.Cu':ring,'B.Cu':ring}}


def track(a,b,layer='F.Cu',net='S',uid='t',width=.15):
    return {'uuid':uid,'net':net,'a':a,'b':b,'width':width,'layer':layer,'g':LineString([a,b]).buffer(width/2,quad_segs=128)}


class ViaCenterTests(unittest.TestCase):
    def audit(self,ts,net='S',pads=(),zones=()):
        return audit_geometry(ts,[via(net)],pads,zones)

    def test_center_endpoint(self):
        self.assertEqual(self.audit([track((8,10),(10,10))])['summary']['candidate_branches'],0)

    def test_two_layers_offset(self):
        r=self.audit([track((8,10),(9.75,10)),track((12,10),(10.2,10),'B.Cu',uid='b')])
        self.assertEqual(r['summary']['candidate_layer_pairs'],2)
        self.assertEqual(r['summary']['candidate_unique_vias'],1)

    def test_center_pass_not_false_candidate(self):
        r=self.audit([track((8,10),(12,10))])
        self.assertEqual(r['coverage'][0]['contacts'][0]['relation'],'center_through_segment')
        self.assertEqual(r['summary']['candidate_branches'],0)

    def test_centered_branch_does_not_hide_offset_branch(self):
        r=self.audit([track((8,10),(10,10)),track((10.2,12),(10.2,10.1),uid='offset')])
        self.assertEqual(r['summary']['candidate_branches'],1)
        self.assertEqual(r['candidates'][0]['offending_contact']['track_uuid'],'offset')

    def test_serial_bend_is_distinguished(self):
        r=self.audit([track((8,10.25),(9.75,10.25)),track((9.75,10.25),(10,10),uid='center')])
        self.assertEqual(r['candidates'][0]['offending_contact']['contact_role'],'serial_approach_to_center')

    def test_tiny_final_segment_inside_drill_still_reaches_center(self):
        r=self.audit([track((8,10.05),(9.95,10.05)),track((9.95,10.05),(10,10),uid='center',width=.05)])
        self.assertEqual(r['candidates'][0]['offending_contact']['contact_role'],'serial_approach_to_center')

    def test_all_off_center_branches_counted(self):
        r=self.audit([track((8,10),(9.8,10)),track((12,10),(10.2,10),uid='other')])
        self.assertEqual(r['summary']['candidate_branches'],2)

    def test_drill_only_not_copper_contact(self):
        r=self.audit([track((9.99,10),(10.01,10),width=.02)])
        self.assertEqual(r['coverage'][0]['contacts'],[])

    def test_near_but_separate_not_contact(self):
        r=self.audit([track((8,10),(9.624,10))])
        self.assertEqual(r['coverage'][0]['contacts'],[])

    def test_other_layer_and_net(self):
        r=self.audit([track((8,10),(9.8,10),net='OTHER'),track((8,10),(10,10),'B.Cu')])
        self.assertEqual(r['coverage'][0]['contacts'],[])
        self.assertEqual(r['coverage'][1]['status'],'centered_track_contact')

    def test_gnd_zone_and_pad_not_disconnect(self):
        z={'uuid':'z','net':'GND','layer':'B.Cu','g':box(9,9,11,11)}
        p={'uuid':'p','pin':'C1.2','net':'GND','layer':'F.Cu','g':box(9,9,11,11)}
        r=self.audit([],net='GND',pads=[p],zones=[z])
        self.assertEqual(r['summary']['status_counts'],{'pad_or_zone_contact':2})

    def test_ground_branch_still_screened(self):
        self.assertEqual(self.audit([track((8,10),(9.8,10),net='GND')],net='GND')['summary']['candidate_branches'],1)

    def test_tolerance_validation(self):
        for t in (0,-1,math.nan,math.inf):
            with self.assertRaises(ValueError):audit_geometry([],[],[],[],t)

    def test_unsupported_board_fails(self):
        class Board:
            def GetCopperLayerCount(self):return 4
        with self.assertRaises(ValueError):validate_board(Board(),None)


if __name__=='__main__':unittest.main()
