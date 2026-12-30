"""Generate all source-backed native QFoundry elements and check GDS/OAS readback."""

import argparse
import json
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from edaq._paths import state_dir  # noqa: E402
from edaq.pdk.providers import QFoundryProvider  # noqa: E402
from edaq.pdk.verification import verify_catalog  # noqa: E402


def main():
    parser = argparse.ArgumentParser(__doc__)
    parser.add_argument("--pdk", default="")
    parser.add_argument(
        "--output", type=Path, default=state_dir(ROOT) / "artifacts/qfoundry_catalog"
    )
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    report = verify_catalog(QFoundryProvider(args.pdk).catalog, args.output)
    print(
        json.dumps(
            {
                key: value
                for key, value in report.items()
                if key not in {"elements", "resources_sha256"}
            },
            indent=2,
        )
    )
    for element in report["elements"]:
        print(f"{element['status']}: {element['element']}")
    if not report["shipped_passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
