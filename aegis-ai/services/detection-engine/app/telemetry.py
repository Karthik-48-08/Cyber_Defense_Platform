"""Translate collector messages into the detection engine's event schema."""
from typing import Any
import json
from pathlib import Path

MONITORED_APPLICATIONS = json.loads(Path(__file__).with_name("monitored_applications.json").read_text(encoding="utf-8"))


def detection_event(message: Any) -> dict[str, Any]:
    if not isinstance(message, dict):
        raise ValueError("Telemetry message must be an object")
    if "schema_version" in message and "source_service" in message:
        message = message.get("payload")
        if not isinstance(message, dict):
            raise ValueError("Telemetry envelope must contain an object payload")

    if "event_type" not in message and "source_type" not in message:
        return message

    event = dict(message)
    aliases = {
        "log_type": (message.get("event_type"), message.get("source_type")),
        "hostname": (message.get("asset_hostname"),),
        "asset_id": (message.get("asset_hostname"), message.get("asset_ip")),
        "timestamp": (message.get("@timestamp"), message.get("ingested_at")),
        "EventID": (message.get("event_code"),),
        "action": (message.get("event_action"),),
    }
    nested_aliases = {
        "network": {"src_ip": "src_ip", "dst_ip": "dst_ip", "src_port": "src_port",
                    "dst_port": "dst_port", "protocol": "protocol", "bytes_out": "bytes_sent",
                    "bytes_in": "bytes_received"},
        "process": {"process_name": "name", "command_line": "command_line",
                    "CommandLine": "command_line", "Image": "path"},
        "dns": {"query": "question_name", "record_type": "question_type"},
        "auth": {"status": "outcome", "src_ip": "source_ip"},
        "user": {"username": "name"},
        "file": {"file_path": "path"},
    }
    for section, fields in nested_aliases.items():
        values = message.get(section)
        if isinstance(values, dict):
            aliases.update({name: (values.get(field),) for name, field in fields.items()})
    for name, candidates in aliases.items():
        if event.get(name) is None:
            for candidate in candidates:
                if candidate is not None:
                    event[name] = candidate
                    break
    return event
