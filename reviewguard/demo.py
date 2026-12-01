"""从独立合成事实开始办理异常发现、裁决、发布及申诉。"""
import tempfile
from pathlib import Path

from . import feeds, publication, rules
from .audit import verify_segment
from .cli import operate
from .contract import encode, require
from .ledger import Desk


def bootstrap(root, at):
    Desk.create(root, {"admin": "admin", "organization": "trust-desk"})
    with Desk(root) as desk:
        def command(name, data):
            return operate(desk, "admin", name, data, at)

        command("install-policy", rules.DEFAULT)
        command("add-shop", {"id": "tea", "organization": "merchant-a", "name": "合成街角茶馆"})
        command("add-shop", {"id": "bread", "organization": "merchant-b", "name": "合成河边面包房"})
        for id_value, organization, role, shop in (
            ("order-feed", "fulfillment", "intake", None),
            ("review-feed", "community", "intake", None),
            ("source-check", "source-verification", "intake", None),
            ("investigator", "intake-audit", "investigator", None),
            ("judge", "review-board", "adjudicator", None),
            ("appeal-judge", "second-board", "adjudicator", None),
            ("auditor", "accounting", "auditor", None),
            ("seller", "merchant-a", "seller", "tea"),
        ):
            body = {"id": id_value, "organization": organization, "role": role}
            if shop:
                body["shop"] = shop
            command("add-member", body)


def exercise(root):
    time = 10_000
    bootstrap(root, time)
    with Desk(root) as desk:
        def run(actor, command, data=None):
            return operate(desk, actor, command, data or {}, time)

        for index in range(3):
            run("order-feed", "register-delivery", {
                "id": f"purchase-{index}", "shop": "tea", "customer": f"viewer-{index}",
                "service": "drink", "completed": time - 60,
            })
        current = [
            {"id": f"review-{index}", "shop": "tea", "customer": f"viewer-{index}", "service": "drink",
             "stars": stars, "comment": "合成服务体验，等候时间较长", "observed": time,
             "delivery": f"purchase-{index}"}
            for index, stars in enumerate((1, 3, 5))
        ]
        received = run("review-feed", "receive-batch", {"id": "first-intake", "reviews": current})
        require(all(item["weight"] == 4 for item in received["items"]), "demo", "已核评价权重不符")
        queue = run("investigator", "review-queue", {"shop": "tea"})
        require(all("similar-evidence" in item["signals"] for item in queue["items"]),
                "demo", "相似线索没有进入复核")
        initial = run("auditor", "score", {"shop":"tea"})
        first = run("auditor", "publish-score", {
            "id": "initial", "shop": "tea", "cursor": initial["cursor"], "previous": None,
        })
        time += 10
        opened = run("investigator", "open-case", {
            "id": "verify-cluster", "shop":"tea", "reviews": [item["id"] for item in current],
            "purpose": "检查同一时间段的相似来件",
        })
        require(run("auditor", "score", {"shop":"tea"})["cursor"] == initial["cursor"],
                "demo", "仅有相似性时不应改动评分")
        verified = run("source-check", "submit-evidence", {
            "id": "individual-proof", "case": opened["id"], "review": "review-1",
            "review_digest": received["items"][1]["fingerprint"], "kind": "source-disavowed",
            "observed": time, "note": "演练来件的来源核验回报",
        })
        decisions = []
        for captured in opened["evidence"]:
            target = captured["review"]
            item = {"review": target, "evidence": captured["digest"], "action": "retain",
                    "basis": "legitimate", "note": "对该条核查后独立确认"}
            if target == "review-1":
                item.update(action="exclude", basis="verified-ineligible", source=verified["digest"])
            decisions.append(item)
        adjudicated = run("judge", "rule-case", {"id": opened["id"], "decisions": decisions})
        interim = run("auditor", "score", {"shop":"tea"})
        require(interim["counted_reviews"] == 2 and interim["weight"] == 8,
                "demo", "裁决没有准确影响单条评价")
        middle = run("auditor", "publish-score", {
            "id": "after-ruling", "shop": "tea", "cursor": interim["cursor"], "previous": first["digest"],
        })
        time += 12
        appeal = run("review-feed", "submit-appeal", {
            "id": "clarification", "case": opened["id"], "review": "review-1", "reason": "取得新的来源核验记录",
        })
    with Desk(root) as desk:
        run("appeal-judge", "decide-appeal", {
            "id": appeal["id"], "original": adjudicated["digest"], "action": "reinstate",
            "basis": "独立复核确认原来件应恢复计分，消费依据仍匹配",
        })
        final = run("auditor", "score", {"shop":"tea"})
        require(final["weighted"] == initial["weighted"] and final["counted_reviews"] == 3,
                "demo", "申诉复核未恢复原评价贡献")
        last = run("auditor", "publish-score", {
            "id": "after-appeal", "shop": "tea", "cursor": final["cursor"], "previous": middle["digest"],
        })
        historical = run("seller", "export-score", {"id": middle["id"]})
        proof = publication.verify({"envelope": historical, "expected": middle["digest"], "shop":"tea"})
        require(proof["score"]["counted_reviews"] == 2, "demo", "更正改写了旧评分")
        journal = run("auditor", "audit-segment")
        end = verify_segment(journal["segment"])
        audit = run("auditor", "verify-shop", {"shop":"tea"})
        require(audit["valid"] and audit["journal"] == end, "demo", "历史账或审计链未通过独立核验")
        linked = exercise_links(root, time)
        return {"before": initial["counted_reviews"], "after_exclusion": interim["counted_reviews"],
                "after_appeal": final["counted_reviews"], "publication": last["digest"],
                "audited": end["seq"], **linked}


def exercise_links(root, time):
    """Two cases with different progress are linked, locally rechecked and separated again."""
    with Desk(root) as desk:
        def run(actor, command, data=None):
            return operate(desk, actor, command, data or {}, time)

        time += 20
        # Two similar evaluations arrive through one signed source; a third arrives separately.
        run("order-feed", "register-delivery", {
            "id": "link-purchase-b", "shop": "bread", "customer": "link-viewer-b",
            "service": "visit", "completed": time - 60,
        })
        key = feeds.make_key(root, {"stream": "bread-comments", "edition": 1})
        run("admin", "register-stream", {
            "id": "bread-comments", "owner": "review-feed", "kind": "review",
            "shop": "bread", "commitment": key["commitment"],
        })
        batch = feeds.seal(root, {
            "stream": "bread-comments", "edition": 1, "sequence": 1, "previous": None,
            "occasion": time, "items": [
                {"id": "link-review-a", "shop": "bread", "customer": "link-viewer-a",
                 "service": "visit", "stars": 2, "comment": "合成服务体验，等候时间较长", "observed": time},
                {"id": "link-review-b", "shop": "bread", "customer": "link-viewer-b", "service": "visit",
                 "stars": 5, "comment": "合成服务体验，等候时间较长", "observed": time,
                 "delivery": "link-purchase-b"},
            ],
        })
        first = run("review-feed", "receive-source", batch)
        require([item["weight"] for item in first["items"]] == [1, 4],
                "demo", "关联演练来件权重不符")
        run("review-feed", "receive-review", {
            "id": "link-review-c", "shop": "bread", "customer": "link-viewer-c", "service": "visit",
            "stars": 4, "comment": "合成服务体验，等候时间较长", "observed": time,
        })
        left = run("investigator", "open-case", {
            "id": "link-early", "shop": "bread", "reviews": ["link-review-a"], "purpose": "先核查来件来源",
        })
        right = run("investigator", "open-case", {
            "id": "link-late", "shop": "bread", "reviews": ["link-review-b", "link-review-c"],
            "purpose": "等待批次来源核查",
        })
        confirmed = run("source-check", "submit-evidence", {
            "id": "link-source-a", "case": left["id"], "review": "link-review-a",
            "review_digest": first["items"][0]["fingerprint"], "kind": "source-confirmed",
            "observed": time, "note": "来源核验确认首条来件独立",
        })
        settled = run("judge", "rule-case", {"id": left["id"], "decisions": [{
            "review": "link-review-a", "evidence": left["evidence"][0]["digest"],
            "action": "retain", "basis": "legitimate", "note": "独立确认保持计分",
        }]})
        link = run("investigator", "register-link", {
            "id": "link-pair", "shop": "bread", "left": left["id"], "right": right["id"],
            "source": confirmed["digest"], "note": "两案来件同批到达，但保留各自核验结果",
            "coverage": [
                {"left_review": "link-review-a", "right_review": "link-review-b",
                 "classification": "shared-material", "note": "同一来源批次转入"},
                {"left_review": "link-review-a", "right_review": "link-review-c",
                 "classification": "similar-wording", "note": "仅文本相近，联系尚未证实"},
            ],
        })
        merged = run("investigator", "merge-link", {"id": link["id"], "expected": link["digest"]})
        require(merged["state"] == "merged", "demo", "关联没有合并调查范围")
        view = run("investigator", "link", {"id": link["id"]})
        require(view["original_rulings"][0]["preserved"], "demo", "合并改写了已决案件")
        pending = {item["review"]: item for item in view["pending"]["right"]}
        require(pending["link-review-b"]["handled_by"] == left["id"], "demo", "同一材料待核对象没有交回先行案件")
        require(pending["link-review-c"]["handled_by"] == right["id"], "demo", "仅表述相近的待核对象不应转交他案")
        check = run("auditor", "link-check", {"id": link["id"]})
        require(not check["requires_adjustment"], "demo", "关联在证据仍有效时已需调整")
        disavowed = run("source-check", "submit-evidence", {
            "id": "link-source-c", "case": right["id"], "review": "link-review-c",
            "review_digest": desk.find("SELECT fingerprint FROM reviews WHERE id=?",
                                        ("link-review-c",), "评价")["fingerprint"],
            "kind": "source-disavowed", "observed": time,
            "note": "现场核验显示该条来源实际不适用",
        })
        check = run("auditor", "link-check", {"id": link["id"]})
        require(check["requires_adjustment"], "demo", "来源不适用后关联未被检出需调整")
        adjusted = run("investigator", "adjust-link", {
            "link": link["id"], "case": right["id"], "reviews": ["link-review-c"],
            "purpose": "来源核验撤回，局部复核该待核对象",
        })
        require(adjusted["case_status"] == "open" and adjusted["peer_untouched"] == left["id"],
                "demo", "局部复核影响了另一案")
        require(adjusted["separated"] == [{"left_review": "link-review-a",
                                          "right_review": "link-review-c"}],
                "demo", "不适用证据未使对应关联重新分开")
        after = run("investigator", "link", {"id": link["id"]})
        require(after["link"]["state"] == "merged" and after["merged_coverage"] == 1,
                "demo", "只有部分关联应保持合并")
        original = run("auditor", "link-ruling", {"link": link["id"], "case": left["id"]})
        require(original["unchanged"] and original["ruling"] == settled["digest"],
                "demo", "原裁决被关联改写")
        audit = run("auditor", "verify-shop", {"shop": "bread"})
        require(audit["valid"], "demo", "关联后审计未通过")
        return {"link_state": after["link"]["state"], "link_separated": after["separated_count"],
                "link_ruling": original["ruling"], "link_pending": len(adjusted["pending_individual"]),
                "disavowed": disavowed["digest"]}


def main():
    with tempfile.TemporaryDirectory(prefix="review-integrity-") as folder:
        print(encode(exercise(Path(folder) / "desk")))


if __name__ == "__main__":
    main()
