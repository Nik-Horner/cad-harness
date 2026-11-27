"""Conservative native identity for retaining checks after diagnostic execution.

Only identical native content, named shape bindings and drawing metadata can
retain a geometry revision. Missing/unsupported state never proves equality.
"""
import json


def capture(session, *, allow_empty=False):
    from build123d import Shape
    from cadai.v10.defeature_trial import content_sha256
    try:
        if session.current_shape is None and not allow_empty:
            return None
        named = [] if session.current_shape is None else [("current", session.current_shape)]
        named.extend(("object:" + key, value) for key, value in session.objects.items())
        named.extend(("variable:" + key, value) for key, value in session.namespace.items()
                     if isinstance(value, Shape))
        if len(named) > 1024 or any(not isinstance(value, Shape) for _, value in named):
            return None
        hashes, rows = {}, []
        for key, value in named:
            identity = id(value)
            if identity not in hashes:
                hashes[identity] = content_sha256(value)
            rows.append((key, hashes[identity]))
        metadata = {key: getattr(session, key, None) for key in
                    ("object_groups", "drawing_annotations", "drawing_page", "geometry_refs")}
        return (tuple(sorted(rows)), json.dumps(metadata, sort_keys=True, allow_nan=False))
    except MemoryError:
        raise
    except Exception:
        return None
