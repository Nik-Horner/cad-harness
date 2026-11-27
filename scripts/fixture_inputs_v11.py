"""Read only the inputs declared by a fixture, shared by both v11 drivers."""
from pathlib import Path


def check_official_inputs(bench, fixture, root, expected):
    """Check an explicit board binding; ordinary authored inputs stay usable."""
    if expected is None:
        return
    import hashlib
    import json
    import re
    import runpy

    if not isinstance(expected, str) or re.fullmatch(r"[0-9a-f]{64}", expected) is None:
        raise ValueError("official input identity must be a lowercase SHA-256")
    installer = runpy.run_path(str(Path(root) / "scripts/install_inputs_v11.py"))
    receipt = installer["identity"](Path(bench), fixtures=[fixture], root=Path(root))
    actual = hashlib.sha256(json.dumps(receipt, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    if actual != expected:
        raise ValueError("declared official inputs do not match this board's locked identity")


def fixture_inputs(directory):
    import yaml

    directory = Path(directory).resolve()
    spec_path = directory / "description.yaml"
    spec = yaml.safe_load(spec_path.read_text(encoding="utf-8")) \
        if spec_path.is_file() else {}
    if not isinstance(spec, dict):
        raise ValueError("description.yaml must describe an object")
    names = spec.get("input_files")
    if names is None:
        names = [p.name for p in sorted(directory.glob("input*.png"))]
        if (directory / "input.step").is_file():
            names.append("input.step")
    if not isinstance(names, list) or any(not isinstance(n, str) for n in names):
        raise ValueError("input_files must be a list of relative file names")
    paths = []
    for name in names:
        if Path(name).is_absolute():
            raise ValueError(f"input must be a relative file name: {name}")
        path = (directory / name).resolve()
        if path == directory or directory not in path.parents:
            raise ValueError(f"input outside fixture: {name}")
        if not path.is_file():
            raise ValueError(f"missing declared input: {name}")
        paths.append(path)
    drawings = [p for p in paths if p.suffix.lower() in (".png", ".jpg", ".jpeg")]
    steps = [p for p in paths if p.suffix.lower() in (".step", ".stp")]
    legacy = directory / "edit_description.txt"
    instruction = str(spec.get("description") or "").strip()
    if not instruction and legacy.is_file():
        instruction = legacy.read_text(encoding="utf-8").strip()
    task_type = spec.get("task_type")
    if task_type is not None and task_type not in ("editing", "generation"):
        raise ValueError(f"unknown task_type: {task_type}")
    is_edit = task_type == "editing" if task_type is not None \
        else (bool(steps) and bool(instruction))
    if is_edit and (len(steps) != 1 or not instruction):
        raise ValueError("editing needs one declared STEP and an instruction")
    if not is_edit and not drawings:
        raise ValueError("generation needs a declared drawing")
    return drawings, (steps[0] if steps else directory / "input.step"), instruction, is_edit


def drawing_task(drawings):
    if not drawings:
        return ""
    names = ", ".join(f"{i}: {p.name}" for i, p in enumerate(drawings, 1))
    return (f"\n\nDeclared drawing sheets: {names}. Call list_drawings(), then "
            "see_drawing(sheet=N) for each sheet before building. Use sheet=N "
            "on sheet_map, grid, ink_probe and project_diff too. Cross-check "
            "details and sections across all sheets; a second sheet is part "
            "of the input, not optional reference material.")
