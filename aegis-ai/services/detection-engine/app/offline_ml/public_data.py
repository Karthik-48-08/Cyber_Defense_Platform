"""Reproducibly sample processed flow CSVs from the official CIC public bucket."""
import csv
import hashlib
import io
import json
import random
from pathlib import Path
from time import sleep
from urllib.parse import quote
from urllib.error import URLError
from urllib.request import Request, urlopen

SOURCE = "https://registry.opendata.aws/cse-cic-ids2018/"
BUCKET = "https://cse-cic-ids2018.s3.amazonaws.com/"
FILES = {
    "train": ("Wednesday-14-02-2018", 358223333, "46c0f45f8e6fe1edf1f08487448c102f-22"),
    "validation": ("Thursday-15-02-2018", 375945899, "eb1dc2ec76efe09c8995f28bfa4c8656-23"),
    "test": ("Friday-16-02-2018", 333723605, "e68ef27c09c98ba91fe3c6b1108a18b9-20"),
}
CATEGORICAL = ("Protocol",)
NUMERIC = ("Flow Duration", "Tot Fwd Pkts", "Tot Bwd Pkts", "TotLen Fwd Pkts", "TotLen Bwd Pkts")
COLUMNS = (*CATEGORICAL, *NUMERIC, "Label")
WINDOWS = 24
WINDOW_BYTES = 196608
ROWS_PER_WINDOW = 96
SAMPLING_SEED = 731


def fetch_range(url, etag, size, start, end):
    request = Request(f"{url}?aegis-range={start}-{end}", headers={"Range": f"bytes={start}-{end}", "If-Match": f'"{etag}"'})
    for attempt in range(4):
        try:
            with urlopen(request, timeout=20) as response:
                if response.status != 206 or response.headers.get("Content-Range") != f"bytes {start}-{end}/{size}":
                    raise ValueError("Official dataset object did not return the expected byte range")
                return response.read()
        except (URLError, OSError):
            if attempt == 3:
                raise
            sleep(0.25 * (attempt + 1))


def download(directory: Path):
    directory.mkdir(parents=True, exist_ok=True)
    manifest = {"source": SOURCE, "sampling_seed": SAMPLING_SEED, "windows": WINDOWS,
                "window_bytes": WINDOW_BYTES, "rows_per_window": ROWS_PER_WINDOW, "partitions": {}}
    for split, (day, size, etag) in FILES.items():
        url = BUCKET + quote(f"Processed Traffic Data for ML Algorithms/{day}_TrafficForML_CICFlowMeter.csv")
        header = fetch_range(url, etag, size, 0, 4095).splitlines()[0].decode("utf-8-sig")
        selected = []
        for window in range(WINDOWS):
            start = (2 * window + 1) * (size - WINDOW_BYTES) // (2 * WINDOWS)
            block = fetch_range(url, etag, size, start, start + WINDOW_BYTES - 1)
            lines = block.decode("utf-8", errors="replace").split("\n")[1:-1]
            raw_rows = csv.DictReader(io.StringIO(header + "\n" + "\n".join(lines)))
            valid_rows = [{name: row[name].strip() for name in COLUMNS} for row in raw_rows
                          if None not in row and all(row.get(name) for name in COLUMNS)
                          and row["Label"] != "Label"]
            randomizer = random.Random(SAMPLING_SEED + window)
            selected.extend(randomizer.sample(valid_rows, min(ROWS_PER_WINDOW, len(valid_rows))))
        path = directory / f"{split}.csv"
        with path.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=COLUMNS, lineterminator="\n")
            writer.writeheader()
            writer.writerows(selected)
        manifest["partitions"][split] = {"day": day, "url": url, "etag": etag, "object_bytes": size,
                                          "sampled_rows": len(selected), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
        print(f"{split}: {len(selected)} sampled flows", flush=True)
    (directory / "source.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    download(parser.parse_args().directory)
