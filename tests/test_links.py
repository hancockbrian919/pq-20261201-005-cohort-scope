import unittest

from reviewguard.rules import DEFAULT
from tests.support import World


class LinkTests(unittest.TestCase):
    def setUp(self):
        self.world = World(self)

    def _two_cases(self, verified=True):
        w = self.world
        first = w.do("review-feed", "receive-review", w.review("a1", verified=verified))
        second = w.do("review-feed", "receive-review", w.review("b1", verified=verified))
        w.do("review-feed", "receive-batch", {"id": "shared-batch", "reviews": [
            w.review("a2"), w.review("b2"), w.review("a3", comment="另一段描述")]})
        left = w.do("investigator", "open-case", {
            "id": "case-left", "shop": "tea", "reviews": ["review-a1", "review-a2"], "purpose": "先行核查",
        })
        right = w.do("investigator", "open-case", {
            "id": "case-right", "shop": "tea", "reviews": ["review-b1", "review-b2"],
            "purpose": "等待来源核查",
        })
        return first, second, left, right

    def _source(self, case="case-right", review="review-b1",
                kind="source-confirmed", id_value="source-1"):
        w = self.world
        return w.do("source-check", "submit-evidence", {
            "id": id_value, "case": case, "review": review,
            "review_digest": w.desk.find("SELECT fingerprint FROM reviews WHERE id=?",
                                          (review,), "评价")["fingerprint"],
            "kind": kind, "observed": w.at, "note": "现场核验记录",
        })

    def _rule(self, case="case-left", review="review-a1", source=None):
        w = self.world
        opened = w.do("investigator", "case", {"id": case})
        decisions = []
        for item in opened["evidence"]:
            row = {"review": item["review"], "evidence": item["digest"],
                   "action": "retain", "basis": "legitimate", "note": "独立核查"}
            if source is not None and item["review"] == review:
                row.update(action="exclude", basis="verified-ineligible", source=source["digest"])
            decisions.append(row)
        return w.do("judge", "rule-case", {"id": case, "decisions": decisions})

    def _link(self, coverage=None, source=None, id_value="link-one",
              left="case-left", right="case-right", **extra):
        w = self.world
        return w.do("investigator", "register-link", {
            "id": id_value, "shop": "tea", "left": left, "right": right,
            "source": source["digest"], "note": "两条线索的实际来源关系",
            "coverage": coverage or [
                {"left_review": "review-a2", "right_review": "review-b2",
                 "classification": "shared-material", "note": "同一批次转入"},
                {"left_review": "review-a1", "right_review": "review-b1",
                 "classification": "independent", "note": "各自具有独立消费凭据"},
                {"left_review": "review-a1", "right_review": "review-b2",
                 "classification": "similar-wording", "note": "表述相近"},
            ], **extra,
        })

    def test_registering_a_link_checks_scope_source_and_actual_coverage(self):
        w = self.world
        self._two_cases()
        source = self._source()
        link = self._link(source=source)
        self.assertEqual(link["relation"], "mixed")
        w.reject("conflict", "investigator", "register-link", {
            "id": "link-one", "shop": "tea", "left": "case-left", "right": "case-right",
            "source": source["digest"], "note": "重复",
            "coverage": [{"left_review": "review-a1", "right_review": "review-b1",
                          "classification": "independent", "note": "重复"}],
        })
        w.reject("decision", "investigator", "register-link", {
            "id": "wrong-shared", "shop": "tea", "left": "case-left", "right": "case-right",
            "source": source["digest"], "note": "不实",
            "coverage": [{"left_review": "review-a1", "right_review": "review-b1",
                          "classification": "shared-material", "note": "并非同批"}],
        })
        w.reject("decision", "investigator", "register-link", {
            "id": "wrong-similar", "shop": "tea", "left": "case-left", "right": "case-right",
            "source": source["digest"], "note": "不实",
            "coverage": [{"left_review": "review-a2", "right_review": "review-b2",
                          "classification": "similar-wording", "note": "原文相同但同批"}],
        })
        w.reject("evidence", "investigator", "register-link", {
            "id": "no-source", "shop": "tea", "left": "case-left", "right": "case-right",
            "source": "9" * 64, "note": "缺少来源",
            "coverage": [{"left_review": "review-a2", "right_review": "review-b2",
                          "classification": "shared-material", "note": "同批"}],
        })
        w.reject("permissions", "seller", "register-link", {
            "id": "seller-link", "shop": "tea", "left": "case-left", "right": "case-right",
            "source": source["digest"], "note": "越权",
            "coverage": [{"left_review": "review-a2", "right_review": "review-b2",
                          "classification": "shared-material", "note": "同批"}],
        })

    def test_independent_classification_needs_separate_purchase_evidence(self):
        w = self.world
        self._two_cases(verified=False)
        source = self._source()
        w.reject("decision", "investigator", "register-link", {
            "id": "unproven", "shop": "tea", "left": "case-left", "right": "case-right",
            "source": source["digest"], "note": "未核消费",
            "coverage": [{"left_review": "review-a1", "right_review": "review-b1",
                          "classification": "independent", "note": "无独立凭据"}],
        })

    def test_merge_keeps_independent_proof_rulings_and_pending_ownership(self):
        w = self.world
        self._two_cases()
        proof = self._source()
        w.do("source-check", "submit-evidence", {
            "id": "left-proof", "case": "case-left", "review": "review-a1",
            "review_digest": w.desk.find("SELECT fingerprint FROM reviews WHERE id=?",
                                          ("review-a1",), "评价")["fingerprint"],
            "kind": "source-confirmed", "observed": w.at, "note": "先行案件独立核验",
        })
        ruling = self._rule()
        link = self._link(source=proof)
        merged = w.do("investigator", "merge-link", {"id": link["id"], "expected": link["digest"]})
        self.assertTrue(w.do("investigator", "merge-link",
                             {"id": link["id"], "expected": link["digest"]})["replayed"])
        self.assertEqual(len(merged["merged_coverage"]), 2)
        self.assertEqual([item["classification"] for item in merged["independent"]], ["independent"])
        view = w.do("investigator", "link", {"id": link["id"]})
        self.assertEqual(view["link"]["state"], "merged")
        left = next(item for item in view["cases"] if item["case"] == "case-left")
        self.assertEqual(left["ruling"]["digest"], ruling["digest"])
        self.assertTrue(view["original_rulings"][0]["preserved"])
        self.assertTrue(left["reviews"][0]["evidence"])
        right_pending = {entry["review"]: entry for entry in view["pending"]["right"]}
        self.assertEqual(right_pending["review-b2"]["handled_by"], "case-left")
        self.assertEqual(right_pending["review-b2"]["basis"], "shared-material")
        self.assertEqual(w.score()["counted_reviews"], 5)
        self.assertEqual(w.do("auditor", "link-ruling", {"link": link["id"], "case": "case-left"})["ruling"],
                         ruling["digest"])

    def test_partial_split_and_local_adjustment_preserve_the_untouched_case(self):
        w = self.world
        self._two_cases()
        proof = self._source()
        ruling = self._rule()
        link = self._link(source=proof)
        w.do("investigator", "merge-link", {"id": link["id"], "expected": link["digest"]})
        separated = w.do("investigator", "split-link", {
            "link": link["id"], "id": "first-split", "expected": link["digest"],
            "coverage": [{"left_review": "review-a1", "right_review": "review-b2"}],
            "reason": "该对证据实际不适用",
        })
        self.assertEqual(separated["state"], "merged")
        self.assertEqual(len(separated["remaining"]), 1)
        adjusted = w.do("investigator", "adjust-link", {
            "link": link["id"], "case": "case-right", "reviews": ["review-b2"],
            "purpose": "局部复核来源不适用",
        })
        self.assertEqual(adjusted["peer_untouched"], "case-left")
        self.assertEqual(adjusted["peer_ruling"], ruling["digest"])
        self.assertEqual(adjusted["separated"], [{"left_review": "review-a2", "right_review": "review-b2"}])
        self.assertEqual(adjusted["pending_individual"], ["review-b2"])
        view = w.do("investigator", "link", {"id": link["id"]})
        self.assertEqual(view["link"]["state"], "split")
        self.assertEqual(view["merged_coverage"], 0)
        self.assertEqual(view["separated_count"], 2)
        self.assertEqual(w.do("investigator", "case", {"id": "case-left"})["status"], "ruled")
        self.assertEqual(w.do("auditor", "link-ruling",
                              {"link": link["id"], "case": "case-left"})["ruling"], ruling["digest"])
        self.assertTrue(w.do("auditor", "verify-shop", {"shop": "tea"})["valid"])

    def test_correcting_a_link_retires_it_and_allows_a_replacement(self):
        w = self.world
        self._two_cases()
        proof = self._source()
        link = self._link(source=proof)
        w.do("investigator", "merge-link", {"id": link["id"], "expected": link["digest"]})
        replacement = self._link(id_value="link-two", source=proof, supersedes=link["id"], coverage=[
            {"left_review": "review-a2", "right_review": "review-b2",
             "classification": "shared-material", "note": "更正后的同一批次"}])
        self.assertEqual(replacement["state"], "registered")
        old = w.do("investigator", "link", {"id": link["id"]})
        self.assertEqual(old["link"]["state"], "corrected")
        self.assertEqual(old["separated_count"], 2)
        w.reject("state", "investigator", "merge-link", {"id": link["id"], "expected": link["digest"]})
        w.reject("scope", "investigator", "register-link", {
            "id": "wrong-group", "shop": "tea", "left": "case-right", "right": "case-left",
            "source": proof["digest"], "note": "错误替代", "supersedes": "link-two",
            "coverage": [{"left_review": "review-b2", "right_review": "review-a2",
                          "classification": "shared-material", "note": "试图用别组替代"}],
        })

    def test_link_check_detects_inapplicable_evidence_and_keeps_rulings_separate(self):
        w = self.world
        self._two_cases()
        proof = self._source()
        link = self._link(source=proof)
        w.do("investigator", "merge-link", {"id": link["id"], "expected": link["digest"]})
        w.do("source-check", "submit-evidence", {
            "id": "disavow-a1", "case": "case-left", "review": "review-a1",
            "review_digest": w.desk.find("SELECT fingerprint FROM reviews WHERE id=?",
                                          ("review-a1",), "评价")["fingerprint"],
            "kind": "source-disavowed", "observed": w.at, "note": "现场核验来源不适用",
        })
        ruling = self._rule(source={"digest": w.desk.scalar(
            "SELECT digest FROM case_evidence WHERE id='disavow-a1'")})
        check = w.do("auditor", "link-check", {"id": link["id"]})
        self.assertTrue(check["requires_adjustment"])
        flagged = next(item for item in check["checks"] if item["left_review"] == "review-a1")
        self.assertEqual(flagged["disqualified_evidence"], ["disavow-a1"])
        # Similarity alone never replaces the individual exclusion ruling.
        self.assertEqual(w.do("auditor", "link-ruling", {"link": link["id"], "case": "case-left"})["ruling"],
                         ruling["digest"])
        self.assertEqual(w.do("auditor", "show-review", {"review": "review-a1"})["weight"], 0)
        # The other case's own ruling is not implied by the link.
        self.assertIsNone(w.desk.row("SELECT * FROM case_rulings WHERE case_id='case-right'"))

    def test_link_check_flags_after_open_case_evidence_turns_disavowed(self):
        w = self.world
        self._two_cases()
        proof = self._source()
        link = self._link(source=proof, coverage=[
            {"left_review": "review-a2", "right_review": "review-b2",
             "classification": "shared-material", "note": "同批"}])
        w.do("investigator", "merge-link", {"id": link["id"], "expected": link["digest"]})
        self.assertFalse(w.do("auditor", "link-check", {"id": link["id"]})["requires_adjustment"])
        w.do("source-check", "submit-evidence", {
            "id": "disavow", "case": "case-right", "review": "review-b2",
            "review_digest": w.desk.find("SELECT fingerprint FROM reviews WHERE id=?",
                                          ("review-b2",), "评价")["fingerprint"],
            "kind": "source-disavowed", "observed": w.at, "note": "现场核验来源不适用",
        })
        check = w.do("auditor", "link-check", {"id": link["id"]})
        self.assertTrue(check["requires_adjustment"])
        self.assertEqual(check["checks"][0]["recommended"], "split")
        adjusted = w.do("investigator", "adjust-link", {
            "link": link["id"], "case": "case-right", "reviews": ["review-b2"],
            "purpose": "来源不适用后局部复核",
        })
        self.assertEqual(adjusted["separated"], [{"left_review": "review-a2", "right_review": "review-b2"}])
        self.assertEqual(w.do("investigator", "link", {"id": link["id"]})["link"]["state"], "split")

    def test_seller_cannot_read_links_or_reroute_cases(self):
        w = self.world
        self._two_cases()
        proof = self._source()
        link = self._link(source=proof)
        for command, body in (
            ("link", {"id": link["id"]}),
            ("links", {"shop": "tea"}),
            ("link-ruling", {"link": link["id"], "case": "case-left"}),
        ):
            w.reject("permissions", "seller", command, body)
        w.reject("permissions", "review-feed", "merge-link", {"id": link["id"], "expected": link["digest"]})

    def test_cross_shop_and_same_case_links_are_rejected(self):
        w = self.world
        self._two_cases()
        proof = self._source()
        for suffix in ("c1", "c2", "c3"):
            w.do("review-feed", "receive-review", w.review(suffix, shop="bread", verified=True))
        w.do("investigator", "open-case", {
            "id": "bread-case", "shop": "bread", "reviews": ["review-c1"], "purpose": "跨店核查",
        })
        w.reject("scope", "investigator", "register-link", {
            "id": "cross-shop", "shop": "tea", "left": "case-left", "right": "bread-case",
            "source": proof["digest"], "note": "跨店",
            "coverage": [{"left_review": "review-a1", "right_review": "review-c1",
                          "classification": "independent", "note": "跨店"}],
        })
        w.reject("decision", "investigator", "register-link", {
            "id": "same-case", "shop": "tea", "left": "case-left", "right": "case-left",
            "source": proof["digest"], "note": "同案",
            "coverage": [{"left_review": "review-a1", "right_review": "review-a2",
                          "classification": "similar-wording", "note": "同案"}],
        })

    def test_link_records_survive_reopen_and_policy_change_does_not_rewrite_them(self):
        w = self.world
        self._two_cases()
        proof = self._source()
        link = self._link(source=proof)
        w.do("investigator", "merge-link", {"id": link["id"], "expected": link["digest"]})
        w.at += 1
        w.do("admin", "install-policy", {**DEFAULT, "revision": 2, "proof_weight": 6})
        w.reopen()
        view = w.do("investigator", "link", {"id": link["id"]})
        self.assertEqual(view["link"]["digest"], link["digest"])
        self.assertEqual(view["link"]["state"], "merged")
        self.assertFalse(w.do("auditor", "link-check", {"id": link["id"]})["requires_adjustment"])
        self.assertTrue(w.do("auditor", "verify-shop", {"shop": "tea"})["valid"])
