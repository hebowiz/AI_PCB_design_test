"""Identity/approval guards for report-only candidate triage."""
import copy
import unittest
from organize_review_candidates import apply_decisions, render

class TriageGuards(unittest.TestCase):
    def setUp(self):
        self.data = {"board_sha256":"abc","classification":{"records":[
            {"id":"P001","kind":"P","class":"判定保留","reason":"old","recommended":"inspect",
             "assessment_source":"heuristic","net":"N","at":[1,2],"exception_approved":False,"evidence":{}}
        ],"network_plans":[]},"raw_detection":{"must":"remain"}}
        self.plan = {"source_sha256":"abc","groups":[{"id":"T01"}],
                     "assignments":{"P001":"T01"},"overrides":{"P001":{"class":"要修正","reason":"observed"}},
                     "coverage":"sample"}
        self.facts = {"P001":{"measured":1}}
    def test_identity_raw_measurements_and_no_approval(self):
        result=apply_decisions(copy.deepcopy(self.data),self.plan,self.facts)
        row=result["classification"]["records"][0]
        self.assertEqual(row["id"],"P001")
        self.assertEqual(row["prior_assessment"]["class"],"判定保留")
        self.assertEqual(result["raw_detection"],self.data["raw_detection"])
        self.assertFalse(row["exception_approved"])
        self.assertFalse(result["candidate_triage"]["cad_modified"])
        second=apply_decisions(copy.deepcopy(result),self.plan,self.facts)
        self.assertEqual(second["candidate_triage"]["before_counts"],{"判定保留":1})
    def test_wrong_board_rejected(self):
        self.plan["source_sha256"]="wrong"
        with self.assertRaises(ValueError):apply_decisions(self.data,self.plan,self.facts)
    def test_missing_assignment_rejected(self):
        self.plan["assignments"]={}
        with self.assertRaises(ValueError):apply_decisions(self.data,self.plan,self.facts)
    def test_unknown_override_rejected(self):
        self.plan["overrides"]["P999"]={"class":"要修正","reason":"bad"}
        with self.assertRaises(ValueError):apply_decisions(self.data,self.plan,self.facts)
    def test_user_approval_not_consumed(self):
        self.data["classification"]["records"][0]["exception_approved"]=True
        with self.assertRaises(ValueError):apply_decisions(self.data,self.plan,self.facts)
    def test_incomplete_images_rejected(self):
        result=apply_decisions(self.data,self.plan,self.facts)
        with self.assertRaises(ValueError):render(result,"<html></html>")
if __name__=="__main__":unittest.main()
