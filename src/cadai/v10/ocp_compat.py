"""Restore the finite geometry aliases needed by existing OCCT callers."""


def install_shape_list_alias():
    import OCP.TopTools as top_tools
    from OCP.TopoDS import TopoDS

    changed = not hasattr(top_tools, "TopTools_ListOfShape")
    if changed:
        from OCP.collections import List_TopoDS_Shape
        top_tools.TopTools_ListOfShape = List_TopoDS_Shape

    casts = []
    for kind in ("Vertex", "Edge", "Wire", "Face", "Shell", "Solid", "CompSolid", "Compound"):
        old = kind + "_s"
        if not hasattr(TopoDS, old):
            setattr(TopoDS, old, staticmethod(getattr(TopoDS, kind)))
            casts.append(old)
    return {"shape_list_alias_installed": changed, "topology_cast_aliases_installed": casts}
