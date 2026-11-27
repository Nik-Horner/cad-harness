"""Owned constant-radius fillet trial, accepted only by located section checks.

Indices are zero-based build123d ``shape.edges()`` indices for exact current
native content. The harness owns publication; this module never changes bindings.
"""
import math
import re
import time
from dataclasses import dataclass

from cadai.v11.defeature_trial import content_sha256
from cadai.v11.material_measure import measure
from cadai.v11.section_witness import evaluate, report_covers_inventory, validate_ledger


LIMITS = ("Selection and section expectations are caller interpretations. Passing "
          "recorded sections does not prove full drawing coverage or preservation "
          "outside those sections. Binary native content identity is not canonical "
          "geometric equivalence across copies or recovery.")
OPTIONS = {"schema_version": 1, "copy_geometry": True, "copy_mesh": False,
           "radius_kind": "constant", "edge_index_origin": "zero-based build123d shape.edges()"}


@dataclass(frozen=True)
class Prepared:
    shape: object
    edges: tuple
    indices: tuple
    radius: float
    input_measurement: dict
    input_sha256: str
    native_version: str


def prepare(shape, radius, edge_indices, expected_native_content_sha256):
    """Validate one explicit current-content selection without editing geometry."""
    import OCP

    if isinstance(radius, bool) or not isinstance(radius, (int, float)) \
            or not math.isfinite(radius) or radius <= 0:
        raise ValueError("radius must be a finite positive number")
    if not isinstance(edge_indices, list) or not 1 <= len(edge_indices) <= 128 \
            or any(type(index) is not int or index < 0 for index in edge_indices):
        raise ValueError("edge_indices must list between 1 and 128 nonnegative integer indices")
    if len(set(edge_indices)) != len(edge_indices):
        raise ValueError("edge_indices must be unique")
    if not isinstance(expected_native_content_sha256, str) \
            or not re.fullmatch(r"[0-9a-f]{64}", expected_native_content_sha256):
        raise ValueError("expected_native_content_sha256 must be a lowercase SHA256")
    measured = measure(shape)
    if measured["solid_count"] != 1 or measured["volume_mm3"] <= 0:
        raise ValueError("fillet input must contain one valid positive-volume solid")
    digest = content_sha256(shape)
    if digest != expected_native_content_sha256:
        raise ValueError("native content changed; inspect current edges before selecting again")
    edges = tuple(shape.edges())
    if any(index >= len(edges) for index in edge_indices):
        raise ValueError("edge index is outside the current shape.edges() list")
    selected = tuple(edges[index] for index in edge_indices)
    if any(first.wrapped.IsSame(second.wrapped)
           for i, first in enumerate(selected) for second in selected[i + 1:]):
        raise ValueError("edge indices must select distinct native edges")
    return Prepared(shape, selected, tuple(edge_indices), float(radius), measured,
                    digest, str(OCP.__version__))


def _complete_sections(ledger, report):
    return (report_covers_inventory(ledger, report) and report.get("status") == "consistent"
            and bool(ledger["sections"])
            and all(section.get("status") == "consistent"
                    and section.get("section_status") == "resolved"
                    and all(item.get("status") == "consistent"
                            for item in section["primitives"] + section["tangencies"])
                    for section in report["sections"]))


def _generated_sections(operation, targets, result, prepared, ledger, checks):
    """Bind each selected native edge to a checked arc on its generated face."""
    from OCP.TopAbs import TopAbs_FACE

    faces, bindings, owners = list(result.faces()), [], {}
    checked_sections = {section["id"]: section for section in checks["sections"]}
    for index, target in zip(prepared.indices, targets):
        generated = list(operation.Generated(target.wrapped))
        generated_indices = []
        if not generated:
            raise ValueError("selected edge has no generated-face history")
        for native in generated:
            matches = [i for i, face in enumerate(faces) if face.wrapped.IsSame(native)]
            if native.ShapeType() != TopAbs_FACE or len(matches) != 1 \
                    or matches[0] in generated_indices or matches[0] in owners:
                raise ValueError("selected-edge generated-face history is ambiguous")
            generated_indices.append(matches[0])
            owners[matches[0]] = index
        binding = {"requested_edge_index": index, "generated_face_indices": generated_indices,
                   "checked_arcs": []}
        for section in ledger["sections"]:
            checked = checked_sections[section["id"]]
            observed = {item["id"]: item for item in checked["primitives"]}
            tolerance = section["tolerance"]["linear_mm"]
            for primitive in section["primitives"]:
                if primitive["kind"] != "arc" \
                        or abs(primitive["radius_mm"] - prepared.radius) > tolerance:
                    continue
                actual = observed[primitive["id"]].get("observed", {})
                face_index = actual.get("source_face_index")
                if type(face_index) is not int or face_index not in generated_indices \
                        or abs(actual.get("radius_mm", math.inf) - prepared.radius) > tolerance:
                    continue
                joins = [join for join in section["tangencies"]
                         if primitive["id"] in (join["first"], join["second"])]
                if not all(any(math.dist(endpoint, join["point"]) <= tolerance for join in joins)
                           for endpoint in (primitive["start"], primitive["end"])):
                    continue
                binding["checked_arcs"].append({"section_id": section["id"],
                                                "primitive_id": primitive["id"],
                                                "generated_face_index": face_index})
        bindings.append(binding)
    return bindings


def run(prepared, section_ledger):
    """Return (checked independent candidate or None, serializable report)."""
    from build123d import Compound
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
    from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet

    report = {"operation": "fillet", "status": "unknown", "committed": False,
              "native_call_executed": False, "native_completed": False,
              "source_native_content_sha256": prepared.input_sha256,
              "input_native_sha256": prepared.input_sha256,
              "requested_edge_indices": list(prepared.indices), "radius_mm": prepared.radius,
              "input_measurement": prepared.input_measurement,
              "native_version": prepared.native_version, "options": dict(OPTIONS),
              "limits": LIMITS, "native_elapsed_s": 0.0}
    candidate = None
    started = time.monotonic()
    try:
        ledger = validate_ledger(section_ledger)
        if not ledger["sections"]:
            raise ValueError("record at least one required located section before a fillet trial")
        if content_sha256(prepared.shape) != prepared.input_sha256:
            raise ValueError("native source changed after preparation; selection is stale")
        copied = BRepBuilderAPI_Copy(prepared.shape.wrapped, copyGeom=True, copyMesh=False)
        copied.Check()
        clone = Compound.cast(copied.Shape())
        if clone.wrapped.IsSame(prepared.shape.wrapped):
            raise ValueError("native trial did not obtain an independent copy")
        clone_edges, targets = list(clone.edges()), []
        for source_edge in prepared.edges:
            mapped = copied.ModifiedShape(source_edge.wrapped)
            matches = [edge for edge in clone_edges if edge.wrapped.IsSame(mapped)]
            if len(matches) != 1 or matches[0].wrapped.IsSame(source_edge.wrapped) \
                    or any(matches[0].wrapped.IsSame(edge.wrapped) for edge in targets):
                raise ValueError("native copied-edge correspondence is unresolved")
            targets.append(matches[0])
        operation = BRepFilletAPI_MakeFillet(clone.wrapped)
        for edge in targets:
            operation.Add(prepared.radius, edge.wrapped)
        report["native_call_executed"] = True
        native_started = time.monotonic()
        try:
            operation.Build()
        finally:
            report["native_elapsed_s"] = round(time.monotonic() - native_started, 6)
        report["native_completed"] = bool(operation.IsDone())
        if not report["native_completed"]:
            raise ValueError("OCCT did not complete the fillet")
        errors, warnings = getattr(operation, "HasErrors", None), getattr(operation, "HasWarnings", None)
        report["error_report_available"], report["warning_report_available"] = callable(errors), callable(warnings)
        if (callable(errors) and errors()) or (callable(warnings) and warnings()):
            raise ValueError("OCCT reported errors or warnings")
        raw = operation.Shape()
        if raw.IsNull():
            raise ValueError("OCCT returned a null shape")
        result = Compound.cast(raw)
        measured = measure(result)
        report["result_measurement"] = measured
        if measured["solid_count"] != 1 or measured["volume_mm3"] <= 0:
            raise ValueError("native result must contain one valid positive-volume solid")
        result = result.solids()[0]
        sections = evaluate(result, ledger)
        report["section_checks"] = sections
        if _complete_sections(ledger, sections):
            bindings = _generated_sections(operation, targets, result, prepared, ledger, sections)
            report["edge_section_bindings"] = bindings
            if all(binding["checked_arcs"] for binding in bindings):
                candidate, report["status"] = result, "consistent"
            else:
                report["error"] = "Every requested edge needs a checked requested-radius arc on its generated face, tangent at both endpoints."
        else:
            report["status"] = "contradicted" if sections.get("status") == "contradicted" else "unknown"
            report["error"] = "Required located section details remain unresolved; fillet candidate is not accepted."
    except MemoryError:
        raise
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {exc}"
    report["elapsed_s"] = round(time.monotonic() - started, 6)
    try:
        preserved = content_sha256(prepared.shape) == prepared.input_sha256
    except MemoryError:
        raise
    except Exception as exc:
        preserved = False
        report["source_check_error"] = f"{type(exc).__name__}: {exc}"
    report["source_preserved"] = preserved
    if not preserved:
        candidate = None
        report.update(status="unknown", error="Native source preservation could not be established; this geometry must not be reused.")
    return candidate, report
