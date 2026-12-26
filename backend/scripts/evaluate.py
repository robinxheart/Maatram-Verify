"""Run the accuracy evaluation and print the headline metrics.

Usage:
    python scripts/evaluate.py [--dataset-only]

`--dataset-only` regenerates the synthetic corpus without running OCR.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db.init_db import init_db  # noqa: E402
from app.db.session import get_session_factory  # noqa: E402
from app.models.accuracy import AccuracyRun  # noqa: E402
from app.services.evaluation import run_evaluation  # noqa: E402
from app.services.synthetic import generate_dataset  # noqa: E402


def _pct(value: float | None) -> str:
    return f"{(value or 0.0) * 100:.1f}%"


def main() -> int:
    if "--dataset-only" in sys.argv[1:]:
        data = generate_dataset(force=True)
        print(
            f"{data['dataset']}: {len(data['cases'])} cases, {len(data['photos'])} photos, "
            f"{len(data.get('authenticity', []))} authenticity samples"
        )
        return 0

    init_db()
    run_id = run_evaluation()
    print(f"stored accuracy run {run_id}")
    print("report: backend/reports/accuracy.md")
    with get_session_factory()() as db:
        run = db.get(AccuracyRun, run_id)
        summary = (run.summary if run is not None else None) or {}
    if summary.get("status") == "completed":
        targets = summary.get("targets", {})
        print(
            "headline: "
            f"field extraction {_pct(summary.get('field_accuracy'))}, "
            f"document fields {_pct(targets.get('document_field_accuracy', {}).get('value'))}, "
            f"mismatch recall {_pct(targets.get('mismatch_recall', {}).get('value'))}, "
            f"photo rules {_pct(targets.get('photo_rule_accuracy', {}).get('value'))}"
        )
        authenticity = summary.get("authenticity")
        if authenticity:
            tampered = authenticity["tampered"]
            clean = authenticity["clean"]
            recompressed = clean["recompressed"]
            target = authenticity.get("clean_routed_target", 0.10)
            print(
                "authenticity (routed to review): "
                f"tampered {_pct(tampered['detection_rate'])} "
                f"({tampered['routed']}/{tampered['total']}), "
                f"clean {_pct(clean['false_positive_rate'])} "
                f"({clean['routed']}/{clean['total']}) "
                f"target<={_pct(target)} "
                f"{'met' if authenticity.get('clean_routed_target_met') else 'above target'}, "
                f"clean recompressed {_pct(recompressed['false_positive_rate'])} "
                f"({recompressed['routed']}/{recompressed['total']}), "
                f"unreliable indicators {_pct(authenticity['unreliable_share'])}"
            )
            for spot in authenticity.get("weak_spots", []):
                print(f"weak spot [{spot['kind']}] {spot['label']}: {spot['detail']}")
        if summary.get("errors"):
            print(f"cases needing attention: {len(summary['errors'])}")
    else:
        print(f"evaluation status: {summary.get('status', 'unknown')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
