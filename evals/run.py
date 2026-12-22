"""Score mapping proposals against the committed layouts. Fails CI on any silent error."""

import json
import sys
from pathlib import Path

from app import mapping, model
from app.synthetic import table
from evals.layouts import LAYOUTS

RESULTS = Path(__file__).parent / "results.json"


def main() -> int:
    use_model = "--model" in sys.argv
    if use_model and not model.enabled():
        sys.exit("--model needs GEMINI_API_KEY")
    total = accepted = silent_errors = reviewed = suggested_right = 0
    details = []
    for seed, (name, layout) in enumerate(LAYOUTS.items(), start=1):
        headers, rows = table([(h, kind) for h, kind, _ in layout], 60, seed)
        columns = mapping.propose(headers, rows)
        if use_model:
            columns = model.suggest(columns)
        for column, (header, _, truth) in zip(columns, layout, strict=True):
            total += 1
            right = column["target"] == (truth.lstrip("?") if truth else None)
            must_ask = bool(truth) and truth.startswith("?")
            if column["review"]:
                reviewed += 1
                suggested_right += right
            else:
                accepted += 1
                if must_ask or not right:
                    silent_errors += 1
                    details.append(f"SILENT ERROR {name}: {header} -> {column['target']}")
            if column["review"] and not right:
                details.append(f"wrong suggestion {name}: {header} -> {column['target']}")
    result = {
        "suggestions_from": "model" if use_model else "rules",
        "layouts": len(LAYOUTS),
        "columns": total,
        "accepted_without_review": accepted,
        "silent_errors": silent_errors,
        "sent_to_review": reviewed,
        "review_suggestions_correct": suggested_right,
    }
    print(json.dumps(result, indent=2))
    print("\n".join(details))
    if not use_model:
        if "--write" in sys.argv:
            RESULTS.write_text(json.dumps(result, indent=2) + "\n")
        elif json.loads(RESULTS.read_text()) != result:
            print("Results differ from evals/results.json. Run `make eval-update` and review them.")
            return 1
    return 1 if silent_errors else 0


if __name__ == "__main__":
    sys.exit(main())
