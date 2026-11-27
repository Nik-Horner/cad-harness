"""v10 = clean copy of v7 (0.6581 / nik6-harness-c-v3) plus bind-then-verify."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import harness_v10


def test_v10_does_not_carry_failed_hatch_experiments():
    src = (ROOT / "scripts" / "harness_v10.py").read_text(encoding="utf-8")
    assert '"section_hatch"' not in harness_v10.OURS
    assert "SECTION FIRST —" not in src
    assert "hatch-disagreement" not in src


def test_v7_file_unchanged_freeze():
    v7 = (ROOT / "scripts" / "harness_v7.py").read_text(encoding="utf-8")
    assert "FOLD FIRST" not in v7
    assert "INK FIRST" not in v7
    assert "claude-fable-5-1" in (ROOT / "scripts" / "run_v10.py").read_text(encoding="utf-8")
    assert "SHEET NOT COMPARED" not in v7
    assert "SOLID DOES NOT MATCH THE INK" not in v7
    assert "section_hatch" not in v7


def _gen_export_srv(monkeypatch, tmp_path, banked=True):
    out = tmp_path / "output.step"
    if banked:
        out.write_text("step", encoding="utf-8")
    monkeypatch.setenv("HARNESS_MODE", "gen")
    monkeypatch.setenv("HARNESS_WORK", str(tmp_path))
    monkeypatch.setenv("HARNESS_OUT", str(out))
    monkeypatch.setenv("HARNESS_PNG", str(tmp_path / "sheet.png"))
    (tmp_path / "sheet.png").write_bytes(b"x")
    monkeypatch.setattr(harness_v10.Server, "_build_tools", lambda self: [])
    srv = harness_v10.Server()
    monkeypatch.setattr(srv, "_census_gate", lambda: ([], None))
    for a in ("_topology_complaint", "_orphan_complaint", "_source_complaint"):
        monkeypatch.setattr(srv, a, lambda: None)

    class ExportTool:
        @staticmethod
        def fn(**kwargs):
            return "Exported"

    class BankTool:
        @staticmethod
        def fn(**kwargs):
            out.write_text("step", encoding="utf-8")
            return {"banked": True, "status": "Exported"}

    monkeypatch.setattr(srv, "_bd_tools", lambda: {"export": ExportTool(),
                                                   "bank_candidate": BankTool()})
    return srv


def test_fold_first_asks_once_on_sheet_metal(monkeypatch, tmp_path):
    monkeypatch.setenv("HARNESS_MODE", "gen")
    monkeypatch.setenv("HARNESS_WORK", str(tmp_path))
    monkeypatch.setenv("HARNESS_PNG", str(tmp_path / "s.png"))
    (tmp_path / "s.png").write_bytes(b"x")
    monkeypatch.setattr(harness_v10.Server, "_build_tools", lambda self: [])
    srv = harness_v10.Server()
    srv.dims = [{"v": 0.33, "labels": "NEUTRAL FACTOR 0.33"}]

    class Exec:
        @staticmethod
        def fn(**kwargs):
            return "built"

    monkeypatch.setattr(srv, "_bd_tools", lambda: {"execute": Exec()})
    first = srv.call("execute", {"code": "x=1"})
    assert "error" in first and "FOLD FIRST" in first["error"]
    second = srv.call("execute", {"code": "x=1"})
    assert second == "built" or (isinstance(second, dict) and "error" not in second)


def test_fold_first_skips_when_not_sheet_metal(monkeypatch, tmp_path):
    monkeypatch.setenv("HARNESS_MODE", "gen")
    monkeypatch.setenv("HARNESS_WORK", str(tmp_path))
    monkeypatch.setenv("HARNESS_PNG", str(tmp_path / "s.png"))
    (tmp_path / "s.png").write_bytes(b"x")
    monkeypatch.setattr(harness_v10.Server, "_build_tools", lambda self: [])
    srv = harness_v10.Server()
    srv.dims = [{"v": 150, "labels": "O150"}]

    class Exec:
        @staticmethod
        def fn(**kwargs):
            return "built"

    monkeypatch.setattr(srv, "_bd_tools", lambda: {"execute": Exec()})
    r = srv.call("execute", {"code": "x=1"})
    assert r == "built" or (isinstance(r, dict) and "error" not in r)


def test_fold_first_catches_model_dim_labels(monkeypatch, tmp_path):
    """103 banked 'neutral (k) factor' and 'bend 1 DOWN angle' — must fire."""
    monkeypatch.setenv("HARNESS_MODE", "gen")
    monkeypatch.setenv("HARNESS_WORK", str(tmp_path))
    monkeypatch.setenv("HARNESS_PNG", str(tmp_path / "s.png"))
    (tmp_path / "s.png").write_bytes(b"x")
    monkeypatch.setattr(harness_v10.Server, "_build_tools", lambda self: [])
    srv = harness_v10.Server()
    srv.dims = [
        {"v": 0.33, "labels": "neutral (k) factor"},
        {"v": 90, "labels": "bend 1 DOWN angle, bend 3 UP angle"},
    ]

    class Exec:
        @staticmethod
        def fn(**kwargs):
            return "built"

    monkeypatch.setattr(srv, "_bd_tools", lambda: {"execute": Exec()})
    first = srv.call("execute", {"code": "x=1"})
    assert "error" in first and "FOLD FIRST" in first["error"]


def test_project_diff_not_compared_blocks_once_then_writes(monkeypatch, tmp_path):
    srv = _gen_export_srv(monkeypatch, tmp_path, banked=True)
    srv._build_n = 1
    first = srv.call("export", {"filename": "output.step"})
    second = srv.call("export", {"filename": "output.step"})
    assert "error" in first and "SHEET NOT COMPARED" in str(first)
    assert "once" in str(first).lower()
    assert second == "Exported" or (isinstance(second, dict) and "error" not in second)


def test_project_diff_disagreement_blocks_once_then_writes(monkeypatch, tmp_path):
    srv = _gen_export_srv(monkeypatch, tmp_path, banked=True)
    srv._build_n = 1
    srv._project_diff = {
        "coverage": 0.40, "excess": 0.40, "outer_excess": 0.35,
        "clusters_mm": [{"kind": "invented", "size_mm": [18, 32]}],
        "built_at": 1,
    }
    first = srv.call("export", {"filename": "output.step"})
    second = srv.call("export", {"filename": "output.step"})
    assert "error" in first and "DOES NOT MATCH THE INK" in str(first)
    assert "TYP is a count" in str(first)
    assert second == "Exported" or (isinstance(second, dict) and "error" not in second)


def test_first_export_always_writes_with_compare_complaint(monkeypatch, tmp_path):
    srv = _gen_export_srv(monkeypatch, tmp_path, banked=False)
    r = srv.call("export", {"filename": "output.step"})
    text = str(r)
    assert "EXPORT BLOCKED" not in text
    assert "SHEET NOT COMPARED" in text
    assert "Exported" in text


def test_folded_sheet_skips_silhouette_gate(monkeypatch, tmp_path):
    srv = _gen_export_srv(monkeypatch, tmp_path, banked=True)
    srv._sheet_profile_called = True
    r = srv.call("export", {"filename": "output.step"})
    assert r == "Exported" or (isinstance(r, dict) and "error" not in r)


def test_ink_first_asks_once_after_disagreeing_overlay(monkeypatch, tmp_path):
    monkeypatch.setenv("HARNESS_MODE", "gen")
    monkeypatch.setenv("HARNESS_WORK", str(tmp_path))
    monkeypatch.setenv("HARNESS_PNG", str(tmp_path / "s.png"))
    (tmp_path / "s.png").write_bytes(b"x")
    monkeypatch.setattr(harness_v10.Server, "_build_tools", lambda self: [])
    srv = harness_v10.Server()
    srv.dims = [{"v": 150, "labels": "O150"}]
    srv._build_n = 1
    srv._project_diff = {
        "coverage": 0.40, "excess": 0.40, "outer_excess": 0.35,
        "clusters_mm": [{"kind": "invented", "size_mm": [18, 32],
                         "at_mm": [40, 12]},
                        {"kind": "missed", "size_mm": [10, 10],
                         "at_mm": [80, 80]}],
        "built_at": 1,
    }

    class Exec:
        @staticmethod
        def fn(**kwargs):
            return "built"

    monkeypatch.setattr(srv, "_bd_tools", lambda: {"execute": Exec()})
    first = srv.call("execute", {"code": "cut()"})
    second = srv.call("execute", {"code": "cut()"})
    assert "error" in first and "INK FIRST" in first["error"]
    assert "TYP is a count" in first["error"]
    assert second == "built" or (isinstance(second, dict) and "error" not in second)


def test_ink_first_skips_when_overlay_matches(monkeypatch, tmp_path):
    monkeypatch.setenv("HARNESS_MODE", "gen")
    monkeypatch.setenv("HARNESS_WORK", str(tmp_path))
    monkeypatch.setenv("HARNESS_PNG", str(tmp_path / "s.png"))
    (tmp_path / "s.png").write_bytes(b"x")
    monkeypatch.setattr(harness_v10.Server, "_build_tools", lambda self: [])
    srv = harness_v10.Server()
    srv.dims = [{"v": 150, "labels": "O150"}]
    srv._build_n = 1
    srv._project_diff = {
        "coverage": 0.90, "excess": 0.05, "outer_excess": 0.04,
        "clusters_mm": [], "built_at": 1,
    }

    class Exec:
        @staticmethod
        def fn(**kwargs):
            return "built"

    monkeypatch.setattr(srv, "_bd_tools", lambda: {"execute": Exec()})
    r = srv.call("execute", {"code": "cut()"})
    assert r == "built" or (isinstance(r, dict) and "error" not in r)


def test_mismatch_resets_early_ink_probe_so_ink_first_fires(monkeypatch, tmp_path):
    """139: section spans set _ink_probed before plan mismatch — must re-ask."""
    monkeypatch.setenv("HARNESS_MODE", "gen")
    monkeypatch.setenv("HARNESS_WORK", str(tmp_path))
    monkeypatch.setenv("HARNESS_PNG", str(tmp_path / "s.png"))
    (tmp_path / "s.png").write_bytes(b"x")
    monkeypatch.setattr(harness_v10.Server, "_build_tools", lambda self: [])
    srv = harness_v10.Server()
    srv.dims = [{"v": 100, "labels": "O100"}]
    srv._build_n = 1
    srv._ink_probed = True
    srv._ink_asked = True
    srv._project_diff = {
        "coverage": 0.33, "excess": 0.10, "outer_excess": 0.08,
        "axis": "top",
        "region": [0.14, 0.18, 0.36, 0.48],
        "clusters_mm": [{"kind": "missed", "size_mm": [277, 262],
                         "at_mm": [157, 159]}],
        "built_at": 1,
    }
    # Simulate project_diff stash path: mismatch clears early probes.
    if srv._overlay_mismatch():
        srv._ink_asked = False
        srv._ink_probed = False
        srv._plan_bound = False

    class Exec:
        @staticmethod
        def fn(**kwargs):
            return "built"

    monkeypatch.setattr(srv, "_bd_tools", lambda: {"execute": Exec()})
    first = srv.call("execute", {"code": "cut()"})
    assert "error" in first and "INK FIRST" in first["error"]
    assert "PLAN" in first["error"] or "LARGE miss" in first["error"]


def test_plan_bind_blocks_export_once_on_large_top_miss(monkeypatch, tmp_path):
    srv = _gen_export_srv(monkeypatch, tmp_path, banked=True)
    srv._build_n = 1
    srv._project_diff = {
        "coverage": 0.33, "excess": 0.10, "outer_excess": 0.08,
        "axis": "top",
        "region": [0.14, 0.18, 0.36, 0.48],
        "clusters_mm": [{"kind": "missed", "size_mm": [277, 262],
                         "at_mm": [157, 159]}],
        "built_at": 1,
    }
    first = srv.call("export", {"filename": "output.step"})
    assert "error" in first and "PLAN OUTLINE UNBOUND" in str(first)
    # Second export: plan waived; geometry mismatch still blocks once.
    second = srv.call("export", {"filename": "output.step"})
    assert "error" in second and "DOES NOT MATCH THE INK" in str(second)
    third = srv.call("export", {"filename": "output.step"})
    assert "Exported" in str(third) or (
        isinstance(third, dict) and "error" not in third)


def test_plan_bind_cleared_by_rays_on_miss_cluster(monkeypatch, tmp_path):
    monkeypatch.setenv("HARNESS_MODE", "gen")
    monkeypatch.setenv("HARNESS_WORK", str(tmp_path))
    monkeypatch.setenv("HARNESS_PNG", str(tmp_path / "s.png"))
    (tmp_path / "s.png").write_bytes(b"x")
    monkeypatch.setattr(harness_v10.Server, "_build_tools", lambda self: [])
    srv = harness_v10.Server()
    srv._build_n = 1
    srv._project_diff = {
        "coverage": 0.33, "excess": 0.10, "outer_excess": 0.08,
        "axis": "top",
        "region": [0.14, 0.18, 0.36, 0.48],
        "clusters_mm": [{"kind": "missed", "size_mm": [277, 262],
                         "at_mm": [157, 159]}],
        "built_at": 1,
    }
    assert srv._plan_bind_needed()
    assert srv._binds_plan_miss({
        "mode": "rays", "centre": [160, 155],
        "region": [0.14, 0.18, 0.36, 0.48],
    })
    assert not srv._binds_plan_miss({
        "mode": "spans", "region": [0.14, 0.18, 0.36, 0.48],
    })


def test_first_massing_execute_does_not_ask_ink(monkeypatch, tmp_path):
    monkeypatch.setenv("HARNESS_MODE", "gen")
    monkeypatch.setenv("HARNESS_WORK", str(tmp_path))
    monkeypatch.setenv("HARNESS_PNG", str(tmp_path / "s.png"))
    (tmp_path / "s.png").write_bytes(b"x")
    monkeypatch.setattr(harness_v10.Server, "_build_tools", lambda self: [])
    srv = harness_v10.Server()
    srv.dims = [{"v": 150, "labels": "O150"}]

    class Exec:
        @staticmethod
        def fn(**kwargs):
            return "built"

    monkeypatch.setattr(srv, "_bd_tools", lambda: {"execute": Exec()})
    r = srv.call("execute", {"code": "x=1"})
    assert r == "built" or (isinstance(r, dict) and "error" not in r)
    assert "INK FIRST" not in str(r)


def test_ink_probe_not_picture_budget(monkeypatch, tmp_path):
    monkeypatch.setenv("HARNESS_MODE", "gen")
    monkeypatch.setenv("HARNESS_WORK", str(tmp_path))
    monkeypatch.setenv("HARNESS_PNG", str(tmp_path / "s.png"))
    (tmp_path / "s.png").write_bytes(b"x")
    monkeypatch.setattr(harness_v10.Server, "_build_tools", lambda self: [])
    srv = harness_v10.Server()
    srv.call("record_dimensions", {"dims": [{"v": 10.0, "labels": "w"}]})
    monkeypatch.setattr(srv, "_call_ours", lambda name, args: {"ok": 1})
    for _ in range(30):
        srv.call("ink_probe", {"region": [0, 0, 1, 1], "mode": "rays"})
    assert getattr(srv, "looks_total", 0) == 0


def test_ink_probe_survives_picture_budget_for_atd(monkeypatch, tmp_path):
    monkeypatch.setenv("HARNESS_MODE", "gen")
    monkeypatch.setenv("HARNESS_WORK", str(tmp_path))
    monkeypatch.setenv("HARNESS_PNG", str(tmp_path / "s.png"))
    (tmp_path / "s.png").write_bytes(b"x")
    monkeypatch.setattr(harness_v10.Server, "_build_tools", lambda self: [])
    srv = harness_v10.Server()
    srv.call("record_dimensions", {"dims": [{"v": 10.0, "labels": "w"}]})
    srv.built_once = True
    srv.looks_total = 16
    monkeypatch.setattr(srv, "_call_ours", lambda name, args: {"bound": True})
    r = srv.call("ink_probe", {"region": [0, 0, 1, 1], "mode": "rays"})
    assert r == {"bound": True}


def test_build_early_gate_uses_inspections_not_pictures(monkeypatch, tmp_path):
    monkeypatch.setenv("HARNESS_MODE", "gen")
    monkeypatch.setenv("HARNESS_WORK", str(tmp_path))
    monkeypatch.setenv("HARNESS_PNG", str(tmp_path / "s.png"))
    (tmp_path / "s.png").write_bytes(b"x")
    monkeypatch.setattr(harness_v10.Server, "_build_tools", lambda self: [])
    srv = harness_v10.Server()
    srv.call("record_dimensions", {"dims": [{"v": 10.0, "labels": "w"}]})
    srv._read_sheets.add(1)
    monkeypatch.setattr(srv, "_call_ours", lambda name, args: {"ok": 1})
    last = None
    for _ in range(8):
        last = srv.call("see_drawing", {"region": [0, 0, 1, 1]})
    msg = str(last)
    assert "inspections" in msg
    assert "of them pictures" in msg
    assert "pictures and nothing built" not in msg


def test_edit_skips_fold_and_silhouette(monkeypatch, tmp_path):
    out = tmp_path / "output.step"
    out.write_text("step", encoding="utf-8")
    monkeypatch.setenv("HARNESS_MODE", "edit")
    monkeypatch.setenv("HARNESS_WORK", str(tmp_path))
    monkeypatch.setenv("HARNESS_OUT", str(out))
    monkeypatch.setattr(harness_v10.Server, "_build_tools", lambda self: [])
    srv = harness_v10.Server()
    srv.dims = [{"v": 0.33, "labels": "NEUTRAL FACTOR"}]
    srv._build_n = 1
    srv._project_diff = {
        "coverage": 0.40, "excess": 0.40, "outer_excess": 0.35,
        "clusters_mm": [], "built_at": 1,
    }

    class Exec:
        @staticmethod
        def fn(**kwargs):
            return "built"

    class ExportTool:
        @staticmethod
        def fn(**kwargs):
            return {"ok": True}

    class BankTool:
        @staticmethod
        def fn(**kwargs):
            return {"banked": True, "status": "Exported"}

    monkeypatch.setattr(srv, "_bd_tools", lambda: {"execute": Exec(),
                                                   "export": ExportTool(),
                                                   "bank_candidate": BankTool()})
    built = srv.call("execute", {"code": "x=1"})
    assert built == "built" or (isinstance(built, dict) and "error" not in built)
    exported = srv.call("export", {"filename": "output.step"})
    assert isinstance(exported, dict) and "error" not in exported
    assert "INK FIRST" not in str(built)


def test_v10_harness_never_imports_selfgrade():
    src = (ROOT / "scripts" / "harness_v10.py").read_text(encoding="utf-8")
    run = (ROOT / "scripts" / "run_v10.py").read_text(encoding="utf-8")
    board = (ROOT / "scripts" / "board_run_v10.py").read_text(encoding="utf-8")
    assert "optimizer.selfgrade" not in src
    assert "optimizer.selfgrade" not in run
    assert '"--brief"' not in board.split("cmd =", 1)[1][:800]
    assert '"--dims"' not in board.split("cmd =", 1)[1][:800]


def test_worked_example_is_dead(monkeypatch, tmp_path):
    monkeypatch.setenv("HARNESS_MODE", "gen")
    monkeypatch.setenv("HARNESS_WORK", str(tmp_path))
    monkeypatch.setenv("HARNESS_PNG", str(tmp_path / "s.png"))
    monkeypatch.setenv("HARNESS_FIXTURE", "103")
    (tmp_path / "s.png").write_bytes(b"x")
    monkeypatch.setattr(harness_v10.Server, "_build_tools", lambda self: [])
    srv = harness_v10.Server()
    listed = srv.call("worked_example", {"action": "list"})
    assert "error" in listed
    assert "source" not in listed
    other = srv.call("worked_example", {"action": "fetch", "id": "108"})
    assert "error" in other and "sheet_profile" in other["error"]


def test_fold_first_does_not_point_at_an_exam_script():
    src = (ROOT / "scripts" / "harness_v10.py").read_text(encoding="utf-8")
    assert "Fetch worked_example" not in src
    assert "fixture-108" not in src
    assert "mcp_examples" not in src
    ours = (ROOT / "prompts" / "v10" / "OURS.md").read_text(encoding="utf-8")
    tools = (ROOT / "prompts" / "v10" / "TOOLS.md").read_text(encoding="utf-8")
    assert "worked_example" not in ours
    assert "worked_example" not in tools
    assert "hand-built scripts" not in ours


def test_execute_refuses_loading_a_step_file(monkeypatch, tmp_path):
    monkeypatch.setenv("HARNESS_MODE", "gen")
    monkeypatch.setenv("HARNESS_WORK", str(tmp_path))
    monkeypatch.setenv("HARNESS_PNG", str(tmp_path / "s.png"))
    (tmp_path / "s.png").write_bytes(b"x")
    monkeypatch.setattr(harness_v10.Server, "_build_tools", lambda self: [])
    srv = harness_v10.Server()
    srv.dims = [{"v": 10, "labels": "O10"}]

    class Exec:
        @staticmethod
        def fn(**kwargs):
            return "should-not-run"

    monkeypatch.setattr(srv, "_bd_tools", lambda: {"execute": Exec()})
    r = srv.call("execute", {
        "code": "from build123d import import_step\n"
                "p = import_step('/tmp/other.step')"})
    assert "error" in r and "CLEAN ROOM" in r["error"]


def test_dims_preload_must_live_in_work_dir(monkeypatch, tmp_path):
    other = tmp_path / "leak.json"
    other.write_text('[{"v": 99, "labels": "stolen"}]', encoding="utf-8")
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.setenv("HARNESS_MODE", "gen")
    monkeypatch.setenv("HARNESS_WORK", str(work))
    monkeypatch.setenv("HARNESS_DIMS", str(other))
    monkeypatch.setenv("HARNESS_PNG", str(tmp_path / "s.png"))
    (tmp_path / "s.png").write_bytes(b"x")
    monkeypatch.setattr(harness_v10.Server, "_build_tools", lambda self: [])
    srv = harness_v10.Server()
    assert srv.dims == []


def test_part_recipe_is_hobby_only(monkeypatch):
    import harness_v10

    fake = [{"name": "execute"}, {"name": "part_recipe"}, {"name": "see_drawing"}]
    monkeypatch.setattr(harness_v10.Server, "_build_tools", lambda self: fake)
    monkeypatch.setenv("HARNESS_FIXTURE", "149")
    board = harness_v10.Server()
    assert "part_recipe" not in [t["name"] for t in board.tools]
    monkeypatch.setenv("HARNESS_FIXTURE", "hobby")
    hobby = harness_v10.Server()
    assert "part_recipe" in [t["name"] for t in hobby.tools]


def test_hobby_export_asks_once_for_a_recipe(monkeypatch):
    import harness_v10

    monkeypatch.setattr(harness_v10.Server, "_build_tools", lambda self: [])
    monkeypatch.setenv("HARNESS_FIXTURE", "hobby")
    monkeypatch.setenv("HARNESS_MODE", "edit")
    srv = harness_v10.Server()

    class ExportTool:
        def fn(self, **kw):
            return {"ok": True}

    monkeypatch.setattr(srv, "_bd_tools", lambda: {"export": ExportTool()})
    first = srv.call("export", {"path": "x.step"})
    assert "part_recipe" in first["error"]
    result = srv.call("export", {"path": "x.step"})
    assert result["ok"] is True and "requirements" in result


def test_part_recipe_builds_in_freecad_and_loads_exact_brep(monkeypatch, tmp_path):
    import pytest

    import harness_v10
    from cadai import freecad as fc

    if not fc.available():
        pytest.skip("FreeCAD not installed")
    monkeypatch.setattr(harness_v10.Server, "_build_tools", lambda self: [])
    monkeypatch.setenv("HARNESS_FIXTURE", "hobby")
    monkeypatch.setenv("HARNESS_WORK", str(tmp_path))
    srv = harness_v10.Server()
    seen = {}

    class Exec:
        def fn(self, code):
            seen["code"] = code
            return {"ok": True}

    monkeypatch.setattr(srv, "_bd_tools", lambda: {"execute": Exec()})
    r = srv.call("part_recipe", {"recipe": {"name": "t", "parts": [{"id": "p", "features": [
        {"id": "s", "kind": "sketch", "inputs": {"plane": "XY"},
         "params": {"entities": [{"type": "rect", "width": 20, "height": 10}]}},
        {"id": "b", "kind": "pad", "name": "Block", "inputs": {"sketch": "s"}, "params": {"distance": 5}}]}]}})
    assert r["built"] and r["bodies"][0]["size_mm"] == [20.0, 10.0, 5.0]
    assert "import_brep" in seen["code"] and "import_step" not in seen["code"]
    assert (tmp_path / "part.FCStd").is_file() and (tmp_path / "recipe.json").is_file()
    # export now passes without the "use part_recipe" ask
    class ExportTool:
        def fn(self, **kw):
            return {"ok": True}

    monkeypatch.setattr(srv, "_bd_tools", lambda: {"export": ExportTool()})
    monkeypatch.setattr(srv, "mode", "edit")
    result = srv.call("export", {"path": "x"})
    assert result["ok"] is True and "requirements" in result


def test_diagnostic_probe_sd_does_not_repeat_the_same_census_block(monkeypatch, tmp_path):
    srv = _gen_export_srv(monkeypatch, tmp_path, banked=True)
    srv._build_n = 1
    srv._project_diff = {"coverage": .40, "excess": .40, "outer_excess": .35,
                         "clusters_mm": [{"kind": "invented", "size_mm": [18, 32]}], "built_at": 1}
    srv._ink_probe = {"sd_mm": 5.62}
    monkeypatch.setattr(srv, "_plan_bind_complaint", lambda: None)
    monkeypatch.setattr(srv, "_silhouette_complaint", lambda:
        "SOLID DOES NOT MATCH THE INK — missed ink. Last ink_probe rays sd=" + str(srv._ink_probe["sd_mm"]) + " mm — trace it.")
    first = srv.call("export", {"filename": "output.step"})
    assert "error" in first
    srv._ink_probe["sd_mm"] = .42
    assert "error" not in srv.call("export", {"filename": "output.step"})
    srv._build_n += 1
    assert "error" in srv.call("export", {"filename": "output.step"})
