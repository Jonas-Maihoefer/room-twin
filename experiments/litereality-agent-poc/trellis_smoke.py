"""Generate one GLB through the university API for a manual connectivity smoke test."""

from __future__ import annotations

import argparse
from pathlib import Path

from trellis_service import RemoteTrellisService


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path, help="A single-object JPG or PNG")
    parser.add_argument("--output", type=Path, default=Path("trellis-smoke-output"))
    parser.add_argument("--asset-id", default="smoke")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    result = RemoteTrellisService().reconstruct(
        [args.image], out_dir=str(args.output), asset_id=args.asset_id, seed=args.seed
    )
    print(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
