"""
Generates realistic synthetic 'netflow' events and posts them to
Detection Engine's /api/v1/events/analyze endpoint, to cross the
100-sample min_samples threshold and trigger automatic Isolation
Forest training for the 'network' model category.

Mix: ~95% benign (common ports, modest byte counts) + ~5% deliberate
outliers (huge transfers, high-risk ports) so the trained model has a
realistic contamination distribution to learn from, matching the
detector's contamination=0.05 setting.

Usage:
    python train_ml_model.py
"""
import json
import random
import time
import urllib.request
import urllib.error
from datetime import datetime, timedelta, timezone

DETECTION_ENGINE_URL = "http://localhost:8004"
ENDPOINT = f"{DETECTION_ENGINE_URL}/api/v1/events/analyze"

ASSETS = ["asset-ws01", "asset-ws03", "asset-dc01", "asset-srv02", "host-001"]
COMMON_PORTS = [80, 443, 53, 22, 25, 110, 143, 993, 995]
HIGH_RISK_PORTS = [4444, 1337, 6666, 9999, 8888]
PROTOCOLS = ["tcp", "udp"]

N_EVENTS = 130
OUTLIER_RATE = 0.05


def random_timestamp():
    now = datetime.now(timezone.utc)
    delta_hours = random.uniform(0, 48)
    ts = now - timedelta(hours=delta_hours)
    return ts.isoformat()


def make_benign_event():
    return {
        "log_type": "netflow",
        "asset_id": random.choice(ASSETS),
        "hostname": random.choice(ASSETS),
        "src_ip": f"10.0.0.{random.randint(2, 250)}",
        "dst_ip": f"{random.randint(1,223)}.{random.randint(0,255)}.{random.randint(0,255)}.{random.randint(1,254)}",
        "dst_port": random.choice(COMMON_PORTS),
        "protocol": random.choice(PROTOCOLS),
        "bytes_in": random.randint(200, 50_000),
        "bytes_out": random.randint(200, 50_000),
        "packets": random.randint(5, 200),
        "duration": round(random.uniform(0.1, 30.0), 2),
        "timestamp": random_timestamp(),
    }


def make_outlier_event():
    return {
        "log_type": "netflow",
        "asset_id": random.choice(ASSETS),
        "hostname": random.choice(ASSETS),
        "src_ip": f"10.0.0.{random.randint(2, 250)}",
        "dst_ip": f"{random.randint(1,223)}.{random.randint(0,255)}.{random.randint(0,255)}.{random.randint(1,254)}",
        "dst_port": random.choice(HIGH_RISK_PORTS),
        "protocol": random.choice(PROTOCOLS),
        "bytes_in": random.randint(5_000_000, 50_000_000),
        "bytes_out": random.randint(5_000_000, 50_000_000),
        "packets": random.randint(5000, 50000),
        "duration": round(random.uniform(300, 3600), 2),
        "timestamp": random_timestamp(),
    }


def post_event(event: dict) -> bool:
    body = json.dumps(event).encode("utf-8")
    req = urllib.request.Request(
        ENDPOINT, data=body, headers={"Content-Type": "application/json"}, method="POST"
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            resp.read()
            return resp.status == 200
    except urllib.error.HTTPError as e:
        print(f"  HTTP {e.code}: {e.read().decode()[:200]}")
        return False
    except Exception as e:
        print(f"  Request failed: {e}")
        return False


def main():
    print(f"Posting {N_EVENTS} synthetic netflow events to {ENDPOINT}")
    print(f"({int(N_EVENTS * (1 - OUTLIER_RATE))} benign, {int(N_EVENTS * OUTLIER_RATE)} outliers)\n")

    success = 0
    for i in range(N_EVENTS):
        event = make_outlier_event() if random.random() < OUTLIER_RATE else make_benign_event()
        ok = post_event(event)
        success += int(ok)

        if (i + 1) % 20 == 0:
            print(f"  {i + 1}/{N_EVENTS} sent ({success} succeeded)")

        time.sleep(0.05)

    print(f"\nDone: {success}/{N_EVENTS} events accepted.")
    print("Checking model status...")

    try:
        with urllib.request.urlopen(f"{DETECTION_ENGINE_URL}/api/v1/models", timeout=10) as resp:
            data = json.loads(resp.read())
            print(json.dumps(data, indent=2))
    except Exception as e:
        print(f"Could not fetch model status: {e}")


if __name__ == "__main__":
    main()