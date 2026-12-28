"""Compare the decisions actually present in consecutive project snapshots."""

DECISION_FIELDS = ("title", "choice", "rationale", "alternatives", "objections", "review_condition", "review_date", "status")
MILESTONE_FIELDS = ("title", "status", "progress", "due_date")


def decision_changes(previous: list[dict], current: list[dict]) -> list[dict]:
    changes = []
    old_decisions = {item["id"]: item for item in previous}
    for item in current:
        old = old_decisions.pop(item["id"], None)
        base = {"type": "decision", "id": item["id"], "topic": item["title"], "version": item["version"]}
        if old is None:
            changes.append({**base, "change": "added"})
            continue
        if old["version"] == item["version"]:
            continue
        base.update(previous_version=old["version"], change="updated")
        for field in DECISION_FIELDS:
            if old.get(field, "") != item.get(field, ""):
                changes.append({**base, "field": field, "before": old.get(field, ""), "after": item.get(field, "")})
        old_steps = {step["id"]: step for step in old.get("milestones", [])}
        for step in item.get("milestones", []):
            prior = old_steps.pop(step["id"], None)
            step_base = {**base, "type": "milestone", "milestone_id": step["id"], "topic": step["title"]}
            if prior is None:
                changes.append({**step_base, "change": "added"})
                continue
            for field in MILESTONE_FIELDS:
                if prior.get(field, "") != step.get(field, ""):
                    changes.append({**step_base, "field": field, "before": prior.get(field, ""), "after": step.get(field, "")})
        # Removed records must not reintroduce their old text into a new prompt.
        changes.extend({"type": "milestone", "id": item["id"], "milestone_id": step_id, "change": "removed"}
                       for step_id in old_steps)
    changes.extend({"type": "decision", "id": item_id, "change": "removed"} for item_id in old_decisions)
    return changes
