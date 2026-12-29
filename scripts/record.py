"""Save the engine's answers to docs/recorded.json, for the GitHub Pages mirror."""
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import app  # noqa: E402
import engine  # noqa: E402

inbox = app.bundled_inbox()
answers = {"now": engine.review(**inbox), **{c: engine.what_if(c, **inbox) for c in engine.CASES}}
for case, answer in answers.items():
    answer.update(case=None if case == "now" else case, orders=inbox["orders"], source={"kind": "recorded"},
                  issues=[], history=[], starts=0)
(ROOT / "docs" / "recorded.json").write_text(json.dumps(answers))
