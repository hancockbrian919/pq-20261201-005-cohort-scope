"""登记有来源与覆盖范围的组间关联，并在合并调查范围时保留独立证据和原裁决。"""
import json

from . import assess, cases, evidence, rules
from .contract import array, choice, encode, fields, fingerprint, key, number, require, sha, text


CLASSES = ("shared-material", "independent", "similar-wording")
MERGEABLE = ("shared-material", "similar-wording")


def _case(desk, actor, case_id):
    row = cases.load(desk, actor, case_id)
    require(row["status"] != "dismissed", "state", "已撤案的案件不能参与关联")
    return row


def _pair_review(desk, case, review_id):
    return desk.find("""
        SELECT q.* FROM case_reviews r JOIN reviews q ON q.id=r.review
        WHERE r.case_id=? AND r.review=?
    """, (case["id"], key(review_id, "关联评价")), "案件评价")


def _link(desk, actor, id_value):
    row = desk.find("SELECT * FROM case_links WHERE id=?", (key(id_value, "关联"),), "关联")
    actor.scope(row["shop"])
    return row


def _payload(link):
    return {"id": link["id"], "shop": link["shop"], "left": link["left_case"],
            "right": link["right_case"], "source": link["source"],
            "coverage": json.loads(link["coverage"]), "relation": link["relation"],
            "note": link["note"], "supersedes": link["supersedes"]}


def _authentic(desk, link):
    return fingerprint(_payload(link)) == link["digest"]


def _materials(desk, review_id):
    tokens = set()
    imported = desk.row("SELECT stream,seq FROM source_reviews WHERE review=?", review_id)
    if imported is not None:
        tokens.add(("source", imported["stream"], imported["seq"]))
    for batch in desk.rows("SELECT id,result FROM batches"):
        try:
            entries = json.loads(batch["result"]).get("items", [])
        except ValueError:
            continue
        if any(entry.get("id") == review_id for entry in entries):
            tokens.add(("batch", batch["id"]))
    return tokens


def _facts(desk, rule, at, left_case, right_case, left, right):
    shared = bool(_materials(desk, left["id"]) & _materials(desk, right["id"]))
    verified = (assess.purchase(desk, left, rule) == "verified"
                and assess.purchase(desk, right, rule) == "verified")
    separate = (left["delivery"] is not None and right["delivery"] is not None
                and left["delivery"] != right["delivery"] and left["customer"] != right["customer"])
    similar = assess.normalized_comment(left["comment"]) == assess.normalized_comment(right["comment"])
    excluded = {"source-disavowed", "service-mismatch"}
    disqualified = [row["id"] for row in
                    (_evidence(desk, left_case["id"], left["id"], at)
                     + _evidence(desk, right_case["id"], right["id"], at))
                    if row["kind"] in excluded]
    return {"shared": shared, "verified": verified, "separate": separate,
            "similar": similar, "disqualified": disqualified}


def _classify(facts, classification):
    if classification == "shared-material":
        require(facts["shared"], "decision", "同一材料结论与实际来源或批次记录不符")
    elif classification == "independent":
        require(not facts["shared"], "decision", "同一材料不能按独立评价登记")
        require(facts["verified"] and facts["separate"], "decision", "独立评价须各有独立且可核实的消费凭据")
    else:
        require(not facts["shared"], "decision", "同一材料不应按表述相近登记")
        require(facts["similar"], "decision", "表述相近结论与原文不符")


def _pair(desk, rule, at, left, right, raw):
    fields(raw, ("left_review", "right_review", "classification", "note"))
    left_review = _pair_review(desk, left, raw["left_review"])
    right_review = _pair_review(desk, right, raw["right_review"])
    require(left_review["id"] != right_review["id"], "decision", "关联须指向不同评价")
    classification = choice(raw["classification"], CLASSES, "关联类别")
    _classify(_facts(desk, rule, at, left, right, left_review, right_review), classification)
    return {"left_review": left_review["id"], "right_review": right_review["id"],
            "classification": classification, "note": text(raw["note"], "关联依据")}


def _coverage(desk, rule, at, left, right, raw):
    pairs = {}
    for item in array(raw, "关联覆盖", 1, 200):
        found = _pair(desk, rule, at, left, right, item)
        pair = (found["left_review"], found["right_review"])
        require(pair not in pairs, "duplicate", "同一评价组合在覆盖内重复")
        pairs[pair] = found
    return [pairs[pair] for pair in sorted(pairs)]


def _relation(coverage):
    classes = {item["classification"] for item in coverage}
    return classes.pop() if len(classes) == 1 else "mixed"


def _source(desk, actor, left, right, raw):
    stamp = sha(raw, "关联来源")
    group = (left["id"], right["id"])
    rows = [row for row in desk.rows("""
        SELECT e.*,m.organization FROM case_evidence e JOIN members m ON m.id=e.author
        WHERE e.digest=? AND e.withdrawn IS NULL
    """, stamp) if row["case_id"] in group]
    require(len(rows) == 1, "evidence", "关联来源须引用本案组中仍有效的核验记录")
    require(rows[0]["organization"] != actor.organization, "independence", "关联来源须独立于经办")
    return stamp


def register(desk, actor, at, body):
    fields(body, ("id", "shop", "left", "right", "source", "coverage", "note"), ("supersedes",))
    id_value = key(body["id"], "关联")
    shop = desk.shop(body["shop"])
    actor.scope(shop["id"])
    left = _case(desk, actor, body["left"])
    right = _case(desk, actor, body["right"])
    require(left["id"] != right["id"], "decision", "关联须指向两个不同案件")
    require(left["shop"] == right["shop"] == shop["id"], "scope", "组间关联须属同一商家")
    actor.independent(shop["organization"])
    require(not desk.scalar("SELECT 1 FROM case_links WHERE id=?", id_value), "conflict", "关联编号已使用")
    rule = rules.latest(desk, at)
    coverage = _coverage(desk, rule, at, left, right, body["coverage"])
    source = _source(desk, actor, left, right, body["source"])
    supersedes = key(body["supersedes"], "被替代关联") if "supersedes" in body else None
    if supersedes is not None:
        retire(desk, actor, at, supersedes, (left["id"], right["id"]))
    payload = {"id": id_value, "shop": shop["id"], "left": left["id"], "right": right["id"],
               "source": source, "coverage": coverage, "relation": _relation(coverage),
               "note": text(body["note"], "关联说明"), "supersedes": supersedes}
    stamp = fingerprint(payload)
    desk.change("""
        INSERT INTO case_links(id,shop,left_case,right_case,relation,source,coverage,note,state,
            registered_by,registered,supersedes,digest) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
    """, id_value, shop["id"], left["id"], right["id"], payload["relation"], source,
        encode(coverage), payload["note"], "registered", actor.id, at, supersedes, stamp)
    desk.event(actor, at, "register-link", id_value, shop=shop["id"], left=left["id"],
               right=right["id"], relation=payload["relation"], digest=stamp)
    return {"id": id_value, "state": "registered", "relation": payload["relation"],
            "source": source, "coverage": coverage, "digest": stamp}


def _merge(desk, link):
    return desk.row("SELECT * FROM link_merges WHERE link=? ORDER BY merged DESC,id DESC LIMIT 1", link["id"])


def _merged_pairs(desk, link):
    merged = _merge(desk, link)
    if merged is None:
        return [], []
    coverage = json.loads(merged["coverage"])
    split = set()
    for row in desk.rows("SELECT coverage FROM link_splits WHERE link=? ORDER BY recorded,id", link["id"]):
        split.update((item["left_review"], item["right_review"]) for item in json.loads(row["coverage"]))
    active = [(item["left_review"], item["right_review"]) for item in coverage
              if (item["left_review"], item["right_review"]) not in split]
    separated = [item for item in coverage if (item["left_review"], item["right_review"]) in split]
    return active, separated


def retire(desk, actor, at, id_value, group):
    old = _link(desk, actor, id_value)
    require(old["state"] != "corrected", "conflict", "被替代关联已经更正")
    require((old["left_case"], old["right_case"]) == group, "scope", "替代关联须针对同一组案件")
    active, _ = _merged_pairs(desk, old)
    if active:
        payload = [{"left_review": left, "right_review": right} for left, right in active]
        stamp = fingerprint({"link": old["id"], "coverage": payload, "reason": "关联更正"})
        desk.change("INSERT INTO link_splits VALUES (?,?,?,?,?,?,?)",
                    "correct-" + stamp[:16], old["id"], encode(payload),
                    "关联更正", actor.id, at, stamp)
        desk.event(actor, at, "split-link", old["id"], id="correct-" + stamp[:16], count=len(payload))
    desk.change("UPDATE case_links SET state='corrected' WHERE id=?", old["id"])
    desk.event(actor, at, "correct-link", old["id"])
    return old


def _evidence(desk, case_id, review_id, at):
    return [{"id": row["id"], "review": row["review"], "kind": row["kind"], "digest": row["digest"],
             "author": row["author"], "organization": row["organization"],
             "observed": row["observed"], "recorded": row["recorded"]}
            for row in evidence.active(desk, case_id, review_id, at)]


def _view(desk, case, rule, at):
    result = []
    for row in desk.rows("""
        SELECT r.review,r.disposition,q.stars FROM case_reviews r
        JOIN reviews q ON q.id=r.review WHERE r.case_id=? ORDER BY r.review
    """, case["id"]):
        original = desk.find("SELECT * FROM reviews WHERE id=?", (row["review"],), "评价")
        current = assess.evaluate(desk, original, rule, at)
        latest = assess.latest(desk, row["review"])
        result.append({
            "review": row["review"], "stars": row["stars"], "disposition": row["disposition"],
            "purchase": current["purchase"], "requires_review": current["requires_review"],
            "assessment": latest["digest"] if latest else None,
            "evidence": _evidence(desk, case["id"], row["review"], at),
        })
    ruling = desk.row("SELECT digest,decided,decided_by FROM case_rulings WHERE case_id=?", case["id"])
    return {"case": case["id"], "status": case["status"], "shop": case["shop"],
            "opened": case["opened"], "closed": case["closed"], "policy": case["policy"],
            "ruling": dict(ruling) if ruling else None, "reviews": result}


def _progress(view):
    return (view["status"] == "ruled",
            sum(len(item["evidence"]) for item in view["reviews"]),
            sum(item["purchase"] == "verified" for item in view["reviews"]))


def _leader(left, right):
    """Pick one case to own a shared-material object deterministically."""
    first, second = _progress(left), _progress(right)
    if first != second:
        return left if first > second else right
    return left if left["case"] < right["case"] else right


def _pending(owner, peer, coverage, active):
    if owner["status"] != "open":
        return []
    own = {row["review"] for row in owner["reviews"]}
    other = {row["review"] for row in peer["reviews"]}
    pairs = [item for item in coverage if (item["left_review"], item["right_review"]) in active]
    related = [item for item in pairs
               if ({item["left_review"], item["right_review"]} & own)
               and ({item["left_review"], item["right_review"]} & other)]
    shared_owner = _leader(owner, peer)["case"]
    result = []
    for row in owner["reviews"]:
        if row["disposition"] is not None:
            continue
        found = [item for item in related if row["review"] in (item["left_review"], item["right_review"])]
        shared = next((item for item in found if item["classification"] == "shared-material"), None)
        similar = next((item for item in found if item["classification"] == "similar-wording"), None)
        chosen = shared or similar
        if chosen is None:
            result.append({"review": row["review"], "basis": "own", "with": None,
                           "handled_by": owner["case"]})
            continue
        with_id = chosen["right_review"] if chosen["left_review"] == row["review"] else chosen["left_review"]
        result.append({"review": row["review"], "basis": chosen["classification"], "with": with_id,
                       "handled_by": shared_owner if shared else owner["case"]})
    return result


def _contributions(desk, left, right):
    items = []
    for review_id in sorted({row["review"] for row in desk.rows(
            "SELECT review FROM case_reviews WHERE case_id IN (?,?)", left["id"], right["id"])}):
        row = desk.find("SELECT * FROM effects WHERE review=?", (review_id,), "评分贡献")
        items.append({"review": review_id, "weight": row["weight"], "stars": row["stars"],
                      "reason": row["reason"], "version": row["version"]})
    return {"items": items,
            "weight": sum(item["weight"] for item in items),
            "weighted": sum(item["weight"] * item["stars"] for item in items)}


def merge(desk, actor, at, body):
    fields(body, ("id", "expected"))
    link = _link(desk, actor, body["id"])
    require(_authentic(desk, link), "integrity", "关联记录与摘要不符")
    require(sha(body["expected"], "关联摘要") == link["digest"], "conflict", "关联已被更正")
    if link["state"] == "merged":
        found = _merge(desk, link)
        require(found is not None, "state", "关联合并记录缺失")
        return {"id": link["id"], "state": "merged", "digest": found["digest"], "replayed": True}
    require(link["state"] == "registered" and at >= link["registered"], "state", "该关联不能合并调查范围")
    left = _case(desk, actor, link["left_case"])
    right = _case(desk, actor, link["right_case"])
    coverage = json.loads(link["coverage"])
    selected = [item for item in coverage if item["classification"] in MERGEABLE]
    require(selected, "decision", "覆盖范围中没有可合并的调查对象")
    rule = rules.latest(desk, at)
    checked = []
    for item in selected:
        facts = _facts(desk, rule, at, left, right,
                       _pair_review(desk, left, item["left_review"]),
                       _pair_review(desk, right, item["right_review"]))
        require(not facts["disqualified"], "evidence", "来源不合格证据使该关联不能合并")
        checked.append(item)
    report = {"link": link["id"], "shop": link["shop"], "merged": at, "pairs": checked,
              "independent": [item for item in coverage if item["classification"] == "independent"],
              "cases": [_view(desk, left, rule, at), _view(desk, right, rule, at)],
              "contributions": _contributions(desk, left, right)}
    stamp = fingerprint(report)
    desk.change("INSERT INTO link_merges VALUES (?,?,?,?,?,?,?)",
                "merge-" + stamp[:16], link["id"], actor.id, at,
                encode(checked), encode(report), stamp)
    desk.change("UPDATE case_links SET state='merged' WHERE id=?", link["id"])
    desk.event(actor, at, "merge-link", link["id"], digest=stamp, count=len(checked))
    return {"id": link["id"], "state": "merged", "digest": stamp,
            "merged_coverage": checked, "independent": report["independent"],
            "contributions": report["contributions"]}


def _requested(raw):
    pairs = []
    for item in array(raw, "拆分覆盖", 1, 200):
        fields(item, ("left_review", "right_review"))
        pair = (key(item["left_review"], "关联评价"), key(item["right_review"], "关联评价"))
        require(pair not in pairs, "duplicate", "拆分覆盖重复")
        pairs.append(pair)
    return pairs


def split(desk, actor, at, body):
    fields(body, ("link", "id", "expected", "coverage", "reason"))
    split_id = key(body["id"], "拆分")
    link = _link(desk, actor, body["link"])
    require(_authentic(desk, link), "integrity", "关联记录与摘要不符")
    require(sha(body["expected"], "关联摘要") == link["digest"], "conflict", "关联已被更正")
    require(link["state"] == "merged" and at >= link["registered"], "state", "关联当前没有合并范围")
    active, _ = _merged_pairs(desk, link)
    requested = _requested(body["coverage"])
    require(all(pair in active for pair in requested), "decision", "拆分对象不在现行合并范围内")
    reason = text(body["reason"], "拆分依据")
    payload = [{"left_review": left, "right_review": right} for left, right in requested]
    stamp = fingerprint({"link": link["id"], "coverage": payload, "reason": reason})
    existing = desk.row("SELECT * FROM link_splits WHERE id=?", split_id)
    if existing:
        require(existing["digest"] == stamp and existing["link"] == link["id"],
                "conflict", "拆分工单已被用于其他事实")
        return {"link": link["id"], "split": split_id, "replayed": True}
    desk.change("INSERT INTO link_splits VALUES (?,?,?,?,?,?,?)",
                split_id, link["id"], encode(payload), reason, actor.id, at, stamp)
    remaining = [pair for pair in active if pair not in set(requested)]
    state = "merged" if remaining else "split"
    desk.change("UPDATE case_links SET state=? WHERE id=?", state, link["id"])
    desk.event(actor, at, "split-link", link["id"], id=split_id, count=len(payload),
               remaining=len(remaining))
    return {"link": link["id"], "split": split_id, "state": state, "separated": payload,
            "remaining": [{"left_review": left, "right_review": right} for left, right in remaining],
            "digest": stamp, "replayed": False}


def _changes(desk, link, report):
    left = desk.find("SELECT * FROM cases WHERE id=?", (link["left_case"],), "案件")
    right = desk.find("SELECT * FROM cases WHERE id=?", (link["right_case"],), "案件")
    before = {item["review"]: item for item in report["contributions"]["items"]}
    after = {item["review"]: item for item in _contributions(desk, left, right)["items"]}
    changes = []
    for review_id in sorted(after):
        old, new = before.get(review_id), after[review_id]
        if old is None:
            changes.append({"review": review_id, "before": None, "after": new})
        elif (old["weight"], old["version"], old["reason"]) != (new["weight"], new["version"], new["reason"]):
            changes.append({"review": review_id, "before": old, "after": new,
                            "difference": new["weight"] - old["weight"]})
    return changes


def show(desk, actor, at, body):
    fields(body, ("id",))
    link = _link(desk, actor, body["id"])
    require(_authentic(desk, link), "integrity", "关联记录与摘要不符")
    coverage = json.loads(link["coverage"])
    left = _case(desk, actor, link["left_case"])
    right = _case(desk, actor, link["right_case"])
    rule = rules.latest(desk, at)
    left_view, right_view = _view(desk, left, rule, at), _view(desk, right, rule, at)
    merged = _merge(desk, link)
    active, separated = _merged_pairs(desk, link)
    active_set = set(active)
    separated_set = {(item["left_review"], item["right_review"]) for item in separated}
    pair_rows = []
    for item in coverage:
        pair = (item["left_review"], item["right_review"])
        pair_rows.append({**item, "merged": pair in active_set, "separated": pair in separated_set})
    splits = [{**row, "coverage": json.loads(row["coverage"])} for row in desk.rows(
        "SELECT id,coverage,reason,actor,recorded,digest FROM link_splits WHERE link=? ORDER BY recorded,id",
        link["id"])]
    report = json.loads(merged["report"]) if merged else None
    return {
        "link": {name: link[name] for name in ("id", "shop", "left_case", "right_case", "relation",
                                               "source", "state", "registered_by", "registered",
                                               "supersedes", "digest")},
        "coverage": pair_rows, "merged_coverage": len(active), "separated_count": len(separated),
        "splits": splits, "merge_digest": merged["digest"] if merged else None,
        "cases": [left_view, right_view],
        "pending": {"left": _pending(left_view, right_view, coverage, active_set),
                    "right": _pending(right_view, left_view, coverage, active_set)},
        "contributions": {
            "at_merge": report["contributions"] if report else None,
            "current": _contributions(desk, left, right),
            "changes": _changes(desk, link, report) if report else [],
        },
        "original_rulings": [{"case": view["case"], **view["ruling"], "preserved": True}
                             for view in (left_view, right_view) if view["ruling"]],
    }


def page(desk, actor, _at, body):
    fields(body, ("shop",), ("after", "limit"))
    shop = desk.shop(body["shop"])["id"]
    actor.scope(shop)
    after = key(body["after"], "关联游标") if "after" in body else ""
    limit = number(body.get("limit", 30), "页长", 1, 100)
    rows = desk.rows("""
        SELECT id,left_case,right_case,relation,state,registered,supersedes,digest
        FROM case_links WHERE shop=? AND id>? ORDER BY id LIMIT ?
    """, shop, after, limit + 1)
    return {"shop": shop, "items": rows[:limit], "next": rows[limit - 1]["id"] if len(rows) > limit else None}


def ruling(desk, actor, _at, body):
    fields(body, ("link", "case"))
    link = _link(desk, actor, body["link"])
    case_id = key(body["case"], "案件")
    require(case_id in (link["left_case"], link["right_case"]), "scope", "该案件不在关联范围内")
    row = desk.find("SELECT * FROM case_rulings WHERE case_id=?", (case_id,), "原裁决")
    merged = _merge(desk, link)
    recorded = None
    if merged is not None:
        recorded = next((item["ruling"]["digest"] for item in json.loads(merged["report"])["cases"]
                         if item["case"] == case_id and item["ruling"]), None)
    return {"link": link["id"], "case": case_id, "ruling": row["digest"],
            "decided": row["decided"], "decided_by": row["decided_by"],
            "body": json.loads(row["body"]), "at_merge": recorded,
            "unchanged": recorded is None or recorded == row["digest"], "affected_by_link": False}


def check(desk, actor, at, body):
    fields(body, ("id",))
    link = _link(desk, actor, body["id"])
    require(_authentic(desk, link), "integrity", "关联记录与摘要不符")
    left = _case(desk, actor, link["left_case"])
    right = _case(desk, actor, link["right_case"])
    rule = rules.latest(desk, at)
    active, _ = _merged_pairs(desk, link)
    active_set = set(active)
    checks = []
    for item in json.loads(link["coverage"]):
        left_review = _pair_review(desk, left, item["left_review"])
        right_review = _pair_review(desk, right, item["right_review"])
        facts = _facts(desk, rule, at, left, right, left_review, right_review)
        try:
            _classify(facts, item["classification"])
            holds = not facts["disqualified"]
        except ValueError:
            holds = False
        pair = (item["left_review"], item["right_review"])
        action = None
        if not holds and pair in active_set:
            action = "split"
        elif not holds:
            action = "correct"
        checks.append({
            "left_review": item["left_review"], "right_review": item["right_review"],
            "classification": item["classification"], "merged": pair in active_set,
            "shared_material": facts["shared"], "both_verified": facts["verified"],
            "separate_deliveries": facts["separate"], "similar_wording": facts["similar"],
            "disqualified_evidence": facts["disqualified"], "claim_holds": holds,
            "recommended": action,
        })
    source = desk.row("SELECT id,withdrawn,recorded FROM case_evidence WHERE digest=?",
                      link["source"])
    return {"link": link["id"], "state": link["state"], "checks": checks,
            "source_active": bool(source and source["withdrawn"] is None),
            "requires_adjustment": any(item["recommended"] for item in checks)
            or not (source and source["withdrawn"] is None)}


def adjust(desk, actor, at, body):
    """Detach locally rechecked evaluations from the shared scope, leaving each case's own ruling intact."""
    fields(body, ("link", "case", "reviews", "purpose"))
    link = _link(desk, actor, body["link"])
    require(_authentic(desk, link), "integrity", "关联记录与摘要不符")
    case_id = key(body["case"], "案件")
    require(case_id in (link["left_case"], link["right_case"]), "scope", "该案件不在关联范围内")
    case = _case(desk, actor, case_id)
    reviews = sorted({key(item, "复核评价") for item in array(body["reviews"], "复核评价", 1, 100)})
    rule = rules.latest(desk, at)
    known = {row["review"] for row in _view(desk, case, rule, at)["reviews"]}
    require(set(reviews) <= known, "scope", "复核对象不属于该案件")
    left = _case(desk, actor, link["left_case"])
    right = _case(desk, actor, link["right_case"])
    active, _ = _merged_pairs(desk, link)
    peer = right if case_id == left["id"] else left
    canceled = [pair for pair in active
                if (pair[0] in reviews or pair[1] in reviews)]
    require(canceled or case["status"] == "open", "decision", "该复核没有可调整的合并范围")
    reason = text(body["purpose"], "复核依据")
    split_id = None
    if canceled:
        payload = [{"left_review": left_id, "right_review": right_id} for left_id, right_id in canceled]
        stamp = fingerprint({"link": link["id"], "coverage": payload, "reason": reason})
        split_id = "adjust-" + stamp[:16]
        if not desk.scalar("SELECT 1 FROM link_splits WHERE id=?", split_id):
            desk.change("INSERT INTO link_splits VALUES (?,?,?,?,?,?,?)",
                        split_id, link["id"], encode(payload), reason, actor.id, at, stamp)
        remaining = [pair for pair in active if pair not in set(canceled)]
        desk.change("UPDATE case_links SET state=? WHERE id=?",
                    "merged" if remaining else "split", link["id"])
    reopened = []
    if case["status"] == "open":
        for review_id in reviews:
            row = _pair_review(desk, case, review_id)
            found = assess.save(desk, row, rule, at)
            desk.change("UPDATE case_reviews SET assessment=?,disposition=NULL WHERE case_id=? AND review=?",
                        found["id"], case["id"], review_id)
            reopened.append(review_id)
    desk.event(actor, at, "adjust-link", link["id"], case=case["id"], reviews=reviews,
               split=split_id)
    return {"link": link["id"], "case": case["id"], "case_status": case["status"],
            "reviews": reviews, "pending_individual": reopened,
            "separated": [{"left_review": left_id, "right_review": right_id}
                          for left_id, right_id in canceled],
            "peer_untouched": peer["id"],
            "peer_ruling": (desk.row("SELECT digest FROM case_rulings WHERE case_id=?", peer["id"]) or {}).get("digest")}
