"""Versioned, data-only event recipes for the isolated simulation lab."""
from datetime import datetime, timedelta
from enum import Enum
from random import Random
from uuid import UUID, uuid4


FIXTURE_VERSION = "application-fixtures-v1"
TARGET_IDS = ("aegis-demo-store", "aegis-employee-portal")


class Scenario(str, Enum):
    NORMAL = "normal_activity"
    AUTH = "authentication_anomaly"
    DENIED = "denied_access"
    TRAFFIC = "abnormal_traffic"
    DATA = "suspicious_data_access"


DESCRIPTIONS = {
    Scenario.NORMAL: ("Normal activity control", "Successful sign-in and routine application activity."),
    Scenario.AUTH: ("Authentication anomaly", "Throttled sign-in observations alongside successful sign-ins."),
    Scenario.DENIED: ("Denied access", "Blocked access to a restricted application operation with successful controls."),
    Scenario.TRAFFIC: ("Abnormal traffic", "Elevated request counts in synthetic application summaries."),
    Scenario.DATA: ("Suspicious data access", "Elevated record counts in synthetic data-access summaries."),
}


def make_plan(target: dict, scenario: Scenario, run_id: UUID, seed: int, timestamp: datetime):
    random = Random(seed)
    store = target["application_id"] == "aegis-demo-store"
    product_activity = ("catalog", "catalog_view") if store else ("directory", "directory_view")
    specs = [("authentication", "login", "success", {}, None)]
    if scenario == Scenario.NORMAL:
        specs.extend([
            (*product_activity, "success", {}, None),
            (("cart" if store else "leave"), ("cart_update" if store else "leave_request"), "success", {}, None),
            ("authentication", "logout", "success", {}, None),
        ])
    elif scenario == Scenario.AUTH:
        specs.extend([("authentication", "login", "rate_limited", {}, scenario.value)] * 2)
        specs.append(("authentication", "login", "success", {}, None))
    elif scenario == Scenario.DENIED:
        operation = "restricted_resource_access" if store else "leave_decide"
        specs.extend([("authorization", operation, "denied", {}, scenario.value)] * 2)
        specs.append(("authorization", operation, "success", {}, None))
    else:
        traffic = scenario == Scenario.TRAFFIC
        category, operation, feature = ("traffic", "request_summary", "request_count") if traffic else ("data_access", "read_summary", "record_count")
        for _ in range(2):
            count = random.randint(220, 360) if traffic else random.randint(55, 100)
            specs.append((category, operation, "success", {feature: count}, scenario.value))
        specs.append((category, operation, "success", {feature: random.randint(2, 12)}, None))

    events, truth = [], {}
    for index, (category, operation, outcome, features, expected) in enumerate(specs):
        occurrence = str(uuid4())
        event = {
            "occurrence_id": occurrence,
            "timestamp": (timestamp + timedelta(milliseconds=index)).isoformat(),
            "application_id": target["application_id"], "environment": target["environment"],
            "category": category, "operation": operation, "outcome": outcome,
            "simulation_run_id": str(run_id),
        }
        if features:
            event["features"] = features
        events.append(event)
        truth[occurrence] = {
            "expected_class": expected or "normal",
            "expected_incident_group": str(run_id) if expected else None,
        }
    return events, truth
