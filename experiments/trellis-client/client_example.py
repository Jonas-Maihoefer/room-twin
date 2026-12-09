"""
Minimal client for the TRELLIS.2 student service.

    pip install requests
    python client_example.py chair.jpg chair.glb --key API_KEY
    python client_example.py chair.jpg chair.glb --key API_KEY --fast   # 512 pipeline, ~3x faster

The service only runs when the lab PC is not in use. If it is busy you get
"This device is currently in use" -- just try again later (or pass --wait to retry automatically).
"""
import argparse
import sys
import time

import requests

BASE = "https://trellis.aurilabs.de"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("image", help="photo of ONE object (jpg/png); a PNG with transparent background is used as-is")
    ap.add_argument("out", help="where to save the .glb")
    ap.add_argument("--key", required=True, help="the shared API key from your course")
    ap.add_argument("--base", default=BASE)
    ap.add_argument("--fast", action="store_true", help="pipeline_type 512 instead of 1024_cascade")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--wait", action="store_true", help="if the device is busy, retry every 5 minutes")
    a = ap.parse_args()
    h = {"X-API-Key": a.key}

    while True:
        with open(a.image, "rb") as f:
            r = requests.post(f"{a.base}/v1/jobs", headers=h, files={"image": f},
                              data={"pipeline_type": "512" if a.fast else "1024_cascade", "seed": a.seed}, timeout=120)
        if r.status_code in (503, 429) and a.wait:
            print(f"{r.json().get('error')} -- retrying in 5 min")
            time.sleep(300)
            continue
        if r.status_code != 202:
            sys.exit(f"HTTP {r.status_code}: {r.text}")
        break
    job = r.json()
    print(f"job {job['id']} queued (position {job.get('position')})")

    while job["status"] not in ("done", "failed"):
        time.sleep(5)
        job = requests.get(f"{a.base}/v1/jobs/{job['id']}", headers=h, timeout=30).json()
        print(f"  {job['status']}" + (f" (position {job['position']})" if job.get("position") else "")
              + (f" - {job['waiting']}" if job.get("waiting") else ""))
    if job["status"] == "failed":
        sys.exit(f"failed: {job.get('error')}")

    r = requests.get(f"{a.base}/v1/jobs/{job['id']}/result.glb", headers=h, timeout=300)
    r.raise_for_status()
    open(a.out, "wb").write(r.content)
    print(f"saved {a.out} ({len(r.content) / 2**20:.1f} MB), timings {job.get('timings')}")


if __name__ == "__main__":
    main()