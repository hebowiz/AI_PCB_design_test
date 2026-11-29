"""Real KiCad parser/subprocess failure tests; only synthetic temporary boards."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import pcbnew as k
import shapely

TOOLS=Path(__file__).resolve().parent
PACKAGES=Path(shapely.__file__).resolve().parent.parent


class FailureTests(unittest.TestCase):
    def run_failure(self,board):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);p=root/'synthetic.kicad_pcb';k.SaveBoard(str(p),board);raw=p.read_bytes()
            out=root/'out';out.mkdir();(out/'inspection.html').write_text('STALE SUCCESS')
            proc=subprocess.run([sys.executable,'-X','utf8',str(TOOLS/'run_board_quality.py'),'--board',str(p),'--out',str(out),'--scratch',str(root/'scratch'),'--packages',str(PACKAGES),'--source-commit','synthetic-fixture'],capture_output=True,text=True,encoding='utf-8')
            self.assertEqual(proc.returncode,2,proc.stdout+proc.stderr)
            result=json.loads((out/'metrics.json').read_text(encoding='utf-8'))
            self.assertEqual(result['execution_status'],'failed')
            self.assertEqual(result['checks']['via_center']['execution_status'],'failed')
            self.assertNotIn('STALE SUCCESS',(out/'inspection.html').read_text(encoding='utf-8'))
            self.assertEqual(raw,p.read_bytes())

    def test_missing_input_replaces_old_success(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);out=root/'out';out.mkdir();(out/'metrics.json').write_text('{"execution_status":"completed"}');(out/'inspection.html').write_text('STALE SUCCESS')
            p=subprocess.run([sys.executable,str(TOOLS/'run_board_quality.py'),'--board',str(root/'missing.kicad_pcb'),'--out',str(out),'--scratch',str(root/'scratch'),'--packages',str(PACKAGES),'--source-commit','synthetic-fixture'],capture_output=True)
            self.assertEqual(p.returncode,2)
            self.assertEqual(json.loads((out/'metrics.json').read_text(encoding='utf-8'))['execution_status'],'failed')
            self.assertNotIn('STALE SUCCESS',(out/'inspection.html').read_text(encoding='utf-8'))

    def test_four_layers_fail_explicitly(self):
        board=k.BOARD();board.SetCopperLayerCount(4);self.run_failure(board)

    def test_arc_fails_explicitly(self):
        board=k.BOARD();arc=k.PCB_ARC(board)
        for method,pt in [('SetStart',(1,1)),('SetMid',(2,2)),('SetEnd',(3,1))]:getattr(arc,method)(k.VECTOR2I(k.FromMM(pt[0]),k.FromMM(pt[1])))
        arc.SetWidth(k.FromMM(.2));arc.SetLayer(k.F_Cu);board.Add(arc);self.run_failure(board)

    def test_special_via_fails_explicitly(self):
        board=k.BOARD();v=k.PCB_VIA(board);v.SetPosition(k.VECTOR2I(k.FromMM(2),k.FromMM(2)));v.SetWidth(k.FromMM(.6));v.SetDrill(k.FromMM(.3));v.SetViaType(k.VIATYPE_MICROVIA);board.Add(v);self.run_failure(board)


if __name__=='__main__':unittest.main()
