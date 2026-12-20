"""One editable decision per exposure. No generation or patch writes here."""

from filelock import FileLock

from .exposures import groups
from .routing import LABELS
from .storage import checked, inside, read, save


def entry(report, first, last, label, reason, *, route=None, boxes=None):
    if len(groups(report, first, last)) != 1:
        raise ValueError("Review exactly one complete exposure.")
    if label not in LABELS:
        raise ValueError("Unknown review label")
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 1000:
        raise ValueError("Supply a short review reason.")
    expected = LABELS[label]
    route = expected if route is None else route
    if route != expected and (label, route) != ("keep", "smear_preserve"):
        raise ValueError("Review route conflicts with label.")
    record = dict(first=first, last=last, label=label, reason=reason.strip(), route=route)
    if boxes is not None:
        if label != "donor" or not isinstance(boxes, list) or not boxes:
            raise ValueError("Supply target boxes for a donor decision only.")
        for box in boxes:
            if not isinstance(box, list) or len(box) != 4 or any(type(x) is not int for x in box):
                raise ValueError("Use [x, y, width, height] in source pixels.")
            x, y, w, h = box
            if (
                min(x, y) < 0
                or min(w, h) < 16
                or x + w > report["video"]["width"]
                or y + h > report["video"]["height"]
            ):
                raise ValueError("Check donor box size and coordinates")
        record["boxes"] = boxes
    return record


def decisions(folder, report=None):
    if report is None:
        _, _, report = checked(folder)
    path = inside(folder, "decisions.json")
    result = {"version": 1, "source_sha256": report["sha256"], "decisions": []}
    if not path.exists():
        return result
    doc = read(path)
    if doc.get("version") != 1 or doc.get("source_sha256") != report["sha256"]:
        raise ValueError("Review source hash or version mismatch")
    if not isinstance(doc.get("decisions"), list):
        raise ValueError("Expected a decisions list")
    seen = set()
    for value in doc["decisions"]:
        try:
            item = entry(report, **value)
        except (TypeError, KeyError) as exc:
            raise ValueError("Invalid decision fields") from exc
        if item["first"] in seen:
            raise ValueError("Conflicting duplicate decisions")
        seen.add(item["first"])
        result["decisions"].append(item)
    return result


def decide(folder, first, last, label, reason, *, route=None, boxes=None, replace=False):
    _, _, report = checked(folder)
    item = entry(report, first, last, label, reason, route=route, boxes=boxes)
    path = inside(folder, "decisions.json")
    with FileLock(str(inside(folder, ".decisions.lock.tmp")), timeout=5):
        doc = decisions(folder, report)
        items = doc["decisions"]
        old = next((d for d in items if d["first"] == first), None)
        if old:
            if old == item:
                return item
            if not replace:
                raise ValueError("Decision already exists. Use --replace to change it.")
            items.remove(old)
        items.append(item)
        items.sort(key=lambda d: d["first"])
        save(doc, path)
    return item


def effective(folder, report):
    overrides = {d["first"]: d for d in decisions(folder, report)["decisions"]}
    return [
        dict(
            hint,
            decision=overrides.get(hint["first"]),
            effective=overrides.get(hint["first"], hint)["route"],
        )
        for hint in report["proposals"]
    ]
