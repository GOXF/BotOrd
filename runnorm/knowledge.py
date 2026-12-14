"""W20: count comparable opportunities since an explicit activation, never days as samples."""
from .actions import Action, has_proof
from .releases import catalog, package
from .store import digest, encode

RULES = {key: source for key, source, _ in catalog.REQUIREMENTS}
KINDS = ("rule", "script", "config")


def candidates(archive):
    """Retain legacy mentions as leads only; a heading date is not an activation timestamp."""
    import lesson_effect
    for date, target, (path, sections) in lesson_effect.rules(archive):
        source = catalog.BY_PATH.get(path) or catalog.BY_PATH.get(path+".md")
        yield dict(archive_date=date, source=source, sections=sections, target=digest(target),
                   candidates=[key for key, src in RULES.items() if src == source], effective=None)


def evaluate(change, samples, now):
    rule = change["rule"]
    if type(now) is not int or now < 0 or rule not in RULES or change["kind"] not in KINDS:
        raise ValueError("unknown stable rule or intervention")
    if not all(change.get(k) for k in ("project", "version", "condition", "lesson", "fix")):
        raise ValueError("unscoped change")
    start = change.get("effective")
    valid = type(start) is int and 0 <= start <= now
    seen, pending, hidden = {}, [], []
    for s in samples:
        if any(s.get(k) != change[k] for k in ("project", "kind", "version", "condition")):
            continue
        key, reference = s.get("id"), s.get("rule")
        if not key:
            raise ValueError("opportunity needs an id")
        if reference != rule:
            synonym = bool(s.get("phrase")) and s["phrase"] in change.get("synonyms", ())
            if reference or not (s.get("candidate") == rule or synonym):
                continue
        at = s.get("at")
        if type(at) is not int or not valid:
            pending.append(key)
            continue
        if not start <= at <= now:
            continue
        if reference != rule and s.get("reviewed") is not True:
            pending.append(key)
            continue
        if s.get("visible") is not True or type(s.get("recurred")) is not bool or not has_proof(s.get("proof")):
            hidden.append(key)
            continue
        value = (at, s["recurred"], digest(s["proof"]))
        if key in seen and seen[key] != value:
            raise ValueError("conflicting outcomes")
        seen[key] = value
    faults = [key for key, (_, bad, _) in seen.items() if bad]
    if not valid:
        status = "生效时间待核"
    elif faults:
        status = "复发"
    elif pending:
        status = "待核"
    elif hidden or change.get("coverage") is not True:
        status = "不可见"
    elif seen:
        status = "已验证"
    else:
        status = "零样本"
    return dict(rule=rule, kind=change["kind"], version=change["version"], effective=start,
                lesson=change["lesson"], fix=change["fix"], status=status,
                cases=len(seen), recurrence=len(faults), counterexamples=sorted(faults),
                rate=len(faults)/len(seen) if seen else None,
                pending=len(set(pending)), hidden=len(set(hidden)))


def publication(project, rule, root, seq):
    if rule not in RULES:
        raise ValueError("not a known rule")
    body = package(root, seq)
    action = Action(project, "publish_rule", rule, str(seq), encode(dict(checksum=digest(body), source=RULES[rule])))
    return action, body


def publish_reviewed(ops, releases, actor, ticket, project, rule, root, seq):
    """Only a privileged local publisher can call this handoff, not the reporting process."""
    action, body = publication(project, rule, root, seq)
    if ops.db is not releases.db or not ops.permitted(actor, action, ticket):
        raise PermissionError("rule publication not approved")
    return releases._append(body)
