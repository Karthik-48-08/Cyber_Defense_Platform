"""Keep the persisted Rules catalog and runtime Sigma policy in sync."""
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.models import DetectionRule, Severity


async def synchronize(db, rules):
    ids = []
    for rule in rules:
        values = {"title": rule.title, "description": rule.description, "mitre_technique": rule.mitre_technique,
                  "mitre_tactic": rule.mitre_tactic, "extra_data": {"tags": rule.tags, "logsource": rule.logsource}}
        statement = insert(DetectionRule).values(rule_id=rule.rule_id, **values, rule_type="sigma",
                                                 severity=Severity(rule.severity), enabled=True)
        await db.execute(statement.on_conflict_do_update(index_elements=["rule_id"], set_=values))
        ids.append(rule.rule_id)
    rows = await db.scalars(select(DetectionRule).where(DetectionRule.rule_id.in_(ids)))
    return {row.rule_id: (row.enabled, row.severity.value) for row in rows}
