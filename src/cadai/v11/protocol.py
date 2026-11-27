"""Native result conversion and error recognition without changing evidence."""
from cadai.v11.common import *


class ProtocolMixin:
    def to_content(self, r):
        # Upstream renders return MCP content blocks, not our {_image: ...}
        # envelope. Stringifying their list turns the PNG into base64 text.
        if hasattr(r, "model_dump"):
            r = r.model_dump(mode="json", by_alias=True, exclude_none=True)
        if isinstance(r, list):
            return [block for item in r for block in self.to_content(item)] \
                or [{"type": "text", "text": "(no output)"}]
        if isinstance(r, dict) and r.get("type") in (
                "image", "audio", "resource", "resource_link"):
            return [r]
        if isinstance(r, dict) and r.get("type") == "text":
            return [{**r, "text": str(r.get("text", ""))}]
        if isinstance(r, str):
            return [{"type": "text", "text": r}]
        if not isinstance(r, dict):
            return [{"type": "text", "text": str(r)}]
        r = dict(r)
        img = r.pop("_image", None)
        blocks = []
        if img:
            blocks.append({"type": "image", "data": img,
                           "mimeType": "image/png"})
        # Source returned by a current-run tool needs to arrive whole.
        src = r.pop("source", None)
        if r:
            blocks.append({"type": "text",
                           "text": json.dumps(r, indent=1, default=str)})
        if src is not None:
            blocks.append({"type": "text", "text": str(src)})
        return blocks or [{"type": "text", "text": "(no output)"}]


    @staticmethod
    def _tool_error(result, name=None):
        if hasattr(result, "model_dump"):
            result = result.model_dump(mode="json", by_alias=True, exclude_none=True)
        if isinstance(result, list):
            return any(ProtocolMixin._tool_error(block, name) for block in result)
        if isinstance(result, str):
            value = result.lstrip()
            try:
                result, _ = json.JSONDecoder().raw_decode(value)
            except (ValueError, TypeError):
                return (value.startswith(("Error:", "Constraint failed"))
                        or name == "render_drawing" and value.startswith("render_drawing error:")
                        or name == "export" and bool(re.search(
                            r"^(?:⚠\s*)?VALIDITY GATE FAIL\b", value, re.M)))
        if not isinstance(result, dict):
            return False
        if result.get("type") == "text":
            return ProtocolMixin._tool_error(result.get("text", ""), name)
        if name == "export" and "export_report" in result \
                and ProtocolMixin._tool_error(result["export_report"], name):
            return True
        return bool(result.get("error") or result.get("isError")) or any(
            result.get(key) is False for key in ("ok", "committed", "banked", "passes_gate"))
