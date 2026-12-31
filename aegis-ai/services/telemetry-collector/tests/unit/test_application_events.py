import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from pydantic import ValidationError

from app.normalizer import normalizer
from app.routers.telemetry import EventIngest, _event_index, ingest_event


class ApplicationEvents(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.payload = {
            "application_id": "demo-store",
            "environment": "local-lab",
            "occurrence_id": str(uuid4()),
            "timestamp": "2026-01-13T10:00:00Z",
            "category": "cart",
            "operation": "cart_update",
            "outcome": "success",
        }

    def event(self, *, asset_id="demo-store-local", **overrides):
        return EventIngest(source_type="application", asset_id=asset_id, payload={**self.payload, **overrides})

    def test_normalization_preserves_application_identity_and_has_stable_event_id(self):
        first = normalizer.normalize(self.event().payload, "application")
        second = normalizer.normalize(self.event().payload, "application")
        self.assertEqual(first["event_id"], second["event_id"])
        self.assertEqual(first["@timestamp"], self.payload["timestamp"])
        for key in ("application_id", "environment", "occurrence_id", "category", "operation", "outcome"):
            self.assertEqual(first[key], self.payload[key])
        self.assertEqual(first["event_type"], "application")

    def test_validation_requires_asset_and_utc_offset_and_rejects_extra_fields(self):
        for overrides in ({"asset_id": None}, {"asset_id": "a/b"}, {"timestamp": "2026-01-13T10:00:00"},
                          {"outcome": "made-up"}, {"unknown_field": "test-fixture"}):
            with self.subTest(overrides=overrides), self.assertRaises(ValidationError):
                self.event(**overrides)

    def test_simulation_metadata_and_features_are_explicit_and_utc_index_is_stable(self):
        run = str(uuid4())
        message = self.event(simulation_run_id=run, features={"request_count": 225}, timestamp="2026-01-14T00:10:00+01:00")
        first = normalizer.normalize(message.payload, "application")
        second = normalizer.normalize(message.payload, "application")
        self.assertEqual(first["simulation_run_id"], run)
        self.assertEqual(first["features"], {"request_count": 225})
        self.assertNotIn(run, first["raw_log"])
        self.assertEqual(first["event_id"], second["event_id"])
        self.assertEqual(_event_index(first), "aegis-events-2026.01.13")
        with self.assertRaises(ValidationError):
            self.event(simulation_run_id=run, features={"request_count": 225, "expected_class": "fixture"})

    async def test_failed_indexing_does_not_acknowledge_or_forward_application_event_to_detection(self):
        with patch("app.kafka_client.get_producer", new_callable=AsyncMock) as producer, \
                patch("app.routers.telemetry._index_event", return_value=False), \
                patch("app.routers.telemetry._publish_to_kafka", new_callable=AsyncMock) as publish:
            receipt = await ingest_event(self.event())
        producer.return_value.publish.assert_awaited_once()
        publish.assert_not_awaited()
        self.assertEqual((receipt.accepted, receipt.failed, receipt.event_ids), (0, 1, []))

    async def test_application_acknowledgment_requires_both_sinks_and_preserves_asset_key(self):
        with patch("app.kafka_client.get_producer", new_callable=AsyncMock), \
                patch("app.routers.telemetry._index_event", return_value=True) as index, \
                patch("app.routers.telemetry._publish_to_kafka", return_value=True) as publish:
            receipt = await ingest_event(self.event())
        indexed = index.await_args.args[1]
        self.assertEqual(indexed["asset_id"], "demo-store-local")
        publish.assert_awaited_once_with(indexed)
        self.assertEqual(receipt.event_ids, [indexed["event_id"]])
