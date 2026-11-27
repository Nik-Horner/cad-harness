"""Recipe validation (pure Python — no FreeCAD needed)."""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cadai.doc import DocError, describe_document, normalize_document  # noqa: E402
from cadai.doc.expr import ExprError, evaluate, references  # noqa: E402

RECIPE = {
    "name": "Pi case",
    "parameters": {"wall": 2, "pi_w": 85},
    "parts": [{"id": "base", "name": "Base", "features": [
        {"id": "outline", "kind": "sketch", "inputs": {"plane": "XY"},
         "params": {"entities": [{"type": "rect", "width": "pi_w + 2*wall", "height": 60, "corner_radius": 4}]}},
        {"id": "floor", "kind": "pad", "inputs": {"sketch": "outline"}, "params": {"distance": 25}},
        {"id": "hollow", "kind": "shell", "inputs": {"openings": {"type": "faces", "of": "floor", "where": ["top"]}},
         "params": {"thickness": "wall"}},
        {"id": "soften", "kind": "fillet", "inputs": {"edges": {"type": "edges", "where": ["top", "radius<3"]}},
         "params": {"radius": 0.8}},
    ]}],
}


def test_normalize_keeps_expressions_and_fills_defaults():
    d = normalize_document(RECIPE)
    feats = d["parts"][0]["features"]
    assert feats[0]["params"]["entities"][0]["width"] == "pi_w + 2*wall"
    assert feats[1]["params"]["direction"] == "normal"
    assert feats[3]["inputs"]["edges"]["where"] == [["top", None], ["radius<", 3.0]]
    assert d["assembly"]["components"][0]["fixed"] is True


def test_flat_features_shortcut_becomes_one_part():
    d = normalize_document({"features": RECIPE["parts"][0]["features"]})
    assert [p["id"] for p in d["parts"]] == ["part"]


@pytest.mark.parametrize("mutate,msg", [
    (lambda r: r["parts"][0]["features"].append({"kind": "sphere"}), "unknown kind"),
    (lambda r: r["parts"][0]["features"][1]["inputs"].update(sketch="later"), "unknown feature 'later'"),
    (lambda r: r["parts"][0]["features"][2]["inputs"]["openings"].update(of="soften"), "comes later"),
    (lambda r: r["parts"][0]["features"][3]["inputs"]["edges"].update(where=["wobbly"]), "unknown edges filter"),
    (lambda r: r["parts"][0]["features"][1]["params"].update(colour="red"), "unknown parameter"),
])
def test_bad_recipes_name_the_problem(mutate, msg):
    import copy

    r = copy.deepcopy(RECIPE)
    mutate(r)
    with pytest.raises(DocError) as e:
        normalize_document(r)
    assert msg in str(e.value)


def test_expressions():
    p = {"wall": 2, "w": "pi_w + 2*wall", "pi_w": 85}
    assert evaluate("w - wall", p) == 87
    assert evaluate("max(6, wall*4)", p) == 8
    assert references("pi_w + 2*wall") == {"pi_w", "wall"}
    with pytest.raises(ExprError):
        evaluate("__import__('os')", p)
    with pytest.raises(ExprError):
        evaluate("a", {"a": "b", "b": "a"})


def test_describe_document_reads_like_steps():
    text = describe_document(normalize_document(RECIPE))
    assert "Pad outline by 25 mm" in text
    assert "Shell, walls wall mm, open at top faces of floor" in text
