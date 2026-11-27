"""V11 drawing review: extracted native behavior with explicit responsibilities."""
from cadai.v11.common import *


class DrawingReviewMixin:
    def _drawing_image(self, name, args, result):
        """Expose only the generated image promised by this upstream call."""
        try:
            payload = json.loads(result) if isinstance(result, str) else dict(result)
        except (TypeError, ValueError):
            return result
        if self._tool_error(payload, name):
            return result
        key = "overview" if name == "prepare_drawing" else "crop"
        if not isinstance(payload.get(key), str):
            return result
        path = Path(payload[key]).resolve()
        expected = ((Path(args["output_dir"]) / "overview.png")
                    if name == "prepare_drawing" else Path(args["output_path"]))
        if path != expected.resolve() or self.work not in path.parents:
            return {"error": "Drawing helper returned an image outside its declared output.",
                    "metadata": payload}
        if path.suffix.lower() != ".png" or not path.is_file():
            return dict(payload, preview_warning="Use a PNG output to receive image content.")
        if path.stat().st_size > 5 * 1024 * 1024:
            return dict(payload, preview_warning="Image exceeds 5 MiB; crop a smaller region.")
        return dict(payload, _image=base64.b64encode(path.read_bytes()).decode("ascii"))


    def _overlay_mismatch(self):
        """Current-solid project_diff vs ink. None if never compared, stale,
        or agreeing. Else (bit-strings, stashed pd)."""
        pd = getattr(self, "_project_diff", None)
        if not isinstance(pd, dict):
            return None
        if pd.get("built_at") != getattr(self, "_build_n", 0):
            return None
        try:
            exc = float(pd.get("excess") or 0)
            oex = float(pd.get("outer_excess") or 0)
            cov = float(pd.get("coverage") or 0)
        except (TypeError, ValueError):
            return None
        bits = []
        if oex > 0.22 or exc > 0.25:
            bits.append(f"invented edges excess={exc:.3f} "
                        f"outer_excess={oex:.3f}")
        if cov < 0.55:
            bits.append(f"missed ink coverage={cov:.3f}")
        if not bits:
            return None
        return bits, pd


    def _large_miss_clusters(self, pd=None):
        """Missed ink blobs big enough to be a feature outline, not a callout.

        139's square-funnel miss was ~277×262 mm on the plan. Annotation
        islands are small; a clover / scallop / pocket field is not.
        """
        pd = pd if pd is not None else getattr(self, "_project_diff", None)
        if not isinstance(pd, dict):
            return []
        out = []
        for c in (pd.get("clusters_mm") or []):
            if not isinstance(c, dict) or c.get("kind") != "missed":
                continue
            sz = c.get("size_mm") or [0, 0]
            try:
                a, b = float(sz[0]), float(sz[1])
            except (TypeError, ValueError, IndexError):
                continue
            if max(a, b) >= 80.0 or (a * b) >= (80.0 * 80.0):
                out.append(c)
        return out


    def _binds_plan_miss(self, args):
        """ink_probe counts as plan bind only if it measures the miss."""
        if not isinstance(args, dict):
            return False
        if str(args.get("mode") or "") != "rays":
            return False
        pd = getattr(self, "_project_diff", None)
        if not isinstance(pd, dict) or pd.get("axis") != "top":
            return False
        if args.get("sheet", 1) != pd.get("sheet", 1):
            return False
        miss = self._large_miss_clusters(pd)
        if not miss:
            return False
        centre = args.get("centre")
        if centre is not None and len(centre) >= 2:
            try:
                cx, cy = float(centre[0]), float(centre[1])
            except (TypeError, ValueError):
                cx = cy = None
            if cx is not None:
                for c in miss:
                    at = c.get("at_mm") or [None, None]
                    try:
                        ax, ay = float(at[0]), float(at[1])
                    except (TypeError, ValueError, IndexError):
                        continue
                    if abs(cx - ax) <= 40.0 and abs(cy - ay) <= 40.0:
                        return True
        # Same crop as the disagreeing plan project_diff also counts —
        # model may ray from the part centre covering the clover.
        preg = pd.get("region")
        areg = args.get("region")
        if preg is not None and areg is not None:
            try:
                if [float(x) for x in preg] == [float(x) for x in areg]:
                    return True
            except (TypeError, ValueError):
                pass
        return False
