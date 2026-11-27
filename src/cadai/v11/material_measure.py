"""Native solid-volume integration for material-difference verification.

The error estimate describes numerical surface integration. It does not certify
the Boolean result, STEP fidelity, topology intent or geometric tolerances.
"""
import math


REQUESTED_RELATIVE_ERROR = 1e-13
LIMITS = ("Integrates exact boundary surfaces with OCCT adaptive Gauss quadrature; "
          "no triangulation or build123d volume fallback. The returned error is "
          "OCCT's numerical estimate, not a mathematical error bound. Boolean "
          "construction and STEP approximation errors are not included. Only "
          "valid solids and compounds containing them are accepted; an empty "
          "compound has zero volume. Internal/external boundary orientations "
          "and open shells are rejected because integration can omit them. "
          "Different solids are summed; overlapping "
          "material is not independently classified.")


def _finite(value, label):
    if isinstance(value, bool) or not isinstance(value, (float, int)) \
            or not math.isfinite(value):
        raise ValueError(f"nonfinite or invalid {label}")
    return float(value)


def _solids(wrapped):
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.TopAbs import TopAbs_COMPOUND, TopAbs_COMPSOLID, TopAbs_SOLID
    from OCP.TopoDS import TopoDS_Iterator

    if wrapped.IsNull() or not BRepCheck_Analyzer(wrapped).IsValid():
        raise ValueError("invalid native material geometry")
    result, pending = [], [wrapped]
    while pending:
        item = pending.pop()
        kind = item.ShapeType()
        if kind == TopAbs_SOLID:
            if any(item.IsSame(other) for other in result):
                raise ValueError("duplicate native solid in material geometry")
            _boundaries(item)
            result.append(item)
        elif kind in (TopAbs_COMPOUND, TopAbs_COMPSOLID):
            iterator = TopoDS_Iterator(item)
            children = []
            while iterator.More():
                children.append(iterator.Value())
                iterator.Next()
            if not children and kind != TopAbs_COMPOUND:
                raise ValueError("empty material geometry must be a compound")
            pending.extend(children)
        else:
            raise ValueError("material geometry contains a loose shell, face, wire, edge or vertex")
    return result


def _boundaries(solid):
    from OCP.BRep import BRep_Tool
    from OCP.TopAbs import TopAbs_SHELL, TopAbs_FACE, TopAbs_FORWARD, TopAbs_REVERSED
    from OCP.TopoDS import TopoDS_Iterator

    shells = TopoDS_Iterator(solid)
    if not shells.More():
        raise ValueError("material solid has no boundary shells")
    while shells.More():
        shell = shells.Value()
        if shell.ShapeType() != TopAbs_SHELL \
                or shell.Orientation() not in (TopAbs_FORWARD, TopAbs_REVERSED):
            raise ValueError("unsupported material boundary shell or orientation")
        if not BRep_Tool.IsClosed_s(shell):
            raise ValueError("material boundary shell is open")
        faces = TopoDS_Iterator(shell)
        if not faces.More():
            raise ValueError("material boundary shell has no faces")
        while faces.More():
            face = faces.Value()
            if face.ShapeType() != TopAbs_FACE \
                    or face.Orientation() not in (TopAbs_FORWARD, TopAbs_REVERSED):
                raise ValueError("unsupported material boundary face or orientation")
            faces.Next()
        shells.Next()


def _integrate(solid):
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from OCP.gp import gp_Pnt

    bounds = Bnd_Box()
    BRepBndLib.Add_s(solid, bounds, useTriangulation=False)
    if bounds.IsVoid() or bounds.IsWhole():
        raise ValueError("material solid has no finite bounding box")
    coordinates = [_finite(value, "solid bound") for value in bounds.Get()]
    center = [low / 2 + high / 2 for low, high in zip(coordinates[:3], coordinates[3:])]
    properties = GProp_GProps(gp_Pnt(*center))
    # Eps is explicit: positional bool/int overloads would select non-adaptive
    # integration. This overload uses boundary surfaces, never tessellation.
    estimated = BRepGProp.VolumeProperties_s(
        solid, properties, Eps=REQUESTED_RELATIVE_ERROR, OnlyClosed=True,
        SkipShared=False)
    volume = _finite(properties.Mass(), "integrated volume")
    estimated = _finite(estimated, "estimated relative integration error")
    if volume <= 0:
        raise ValueError("native material solid must have positive integrated volume")
    if estimated < 0:
        raise ValueError("native material integration reported failure")
    absolute = _finite(volume * estimated, "estimated absolute integration error")
    return volume, estimated, absolute


def envelope(shape):
    """Read a native envelope without mesh or shape-tolerance inflation.

    These coordinates can signal an ambiguous zero difference; agreement does
    not certify material equality. OCCT's numerical curve tolerances still apply.
    """
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib

    if shape is None or not hasattr(shape, "wrapped") or shape.wrapped is None \
            or shape.wrapped.IsNull():
        raise ValueError("missing native material geometry")
    bounds = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape.wrapped, bounds, useTriangulation=False, useShapeTolerance=False)
    if bounds.IsVoid() or bounds.IsWhole():
        raise ValueError("material geometry has no finite envelope")
    values = [_finite(value, "native envelope coordinate") for value in bounds.Get()]
    return {"min": values[:3], "max": values[3:],
            "method": "OCCT exact-surface optimal bounds without shape-tolerance inflation",
            "limits": "Native numerical curve tolerances remain; equal envelopes do not prove material equality."}


def measure(shape):
    """Return measured mm3 and integration uncertainty without changing geometry.

    CAD imports are lazy. Unsupported or invalid topology raises ValueError;
    failure to achieve requested numerical precision remains an explicit report.
    """
    if shape is None or not hasattr(shape, "wrapped"):
        raise ValueError("missing native material geometry")
    wrapped = shape.wrapped
    if wrapped is None:
        raise ValueError("missing native material geometry")
    solids = _solids(wrapped)
    values = [_integrate(solid) for solid in solids]
    volume = _finite(math.fsum(value[0] for value in values), "total integrated volume")
    absolute = _finite(math.fsum(value[2] for value in values), "total estimated absolute integration error")
    relative = absolute / volume if volume else 0.0
    return {"volume_mm3": volume,
            "method": "OCCT adaptive exact-surface Gauss integration" if solids else "valid empty compound",
            "requested_relative_error": REQUESTED_RELATIVE_ERROR,
            "estimated_relative_error": _finite(relative, "total estimated relative integration error"),
            "estimated_absolute_error_mm3": absolute,
            "precision_achieved": all(value[1] <= REQUESTED_RELATIVE_ERROR for value in values),
            "solid_count": len(solids), "limits": LIMITS}
