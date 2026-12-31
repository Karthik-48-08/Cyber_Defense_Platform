#!/usr/bin/env bash
set -euo pipefail

bootstrap=kafka:29092
existing="$(kafka-topics --bootstrap-server "$bootstrap" --list)"
topics=(
    assets.discovered telemetry.raw telemetry.normalized threat-intel.feeds threat-intel.enriched
    detections.alerts detections.correlated incidents.created incidents.updated agents.tasks agents.results
    response.proposed response.approved response.executed graph.updates audit.events
)
for topic in "${topics[@]}"; do
    name="aegis.$topic"
    if grep -Fxq "$name" <<< "$existing"; then
        continue
    fi
    partitions=3
    if [[ "$topic" = telemetry.* ]]; then partitions=6; fi
    kafka-topics --bootstrap-server "$bootstrap" --create --if-not-exists --topic "$name" --partitions "$partitions" --replication-factor 1
done
echo 'Isolated Kafka topics are ready.'
