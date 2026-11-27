"""V11 catalog: extracted native behavior with explicit responsibilities."""
from cadai.v11.common import *


class CatalogMixin:
    def _build_tools(self):
        # CACHED IN A FIXED PLACE, NOT PER RUN.
        #
        # Building this list imports build123d_mcp, which takes seconds, and the
        # CLI does not wait: the server comes back "status": "pending" with zero
        # tools granted and the session opens without them. A per-work-dir cache
        # is never warm on a fresh fixture, which is every fixture.
        cache = tool_cache_path()
        expected_cache = os.environ.get("HARNESS_TOOL_CACHE_SHA256")
        self._cache_ready = False
        cache.parent.mkdir(parents=True, exist_ok=True)
        # KEYED ON OUR TOOL NAMES, OR A NEW TOOL SHIPS INVISIBLE. The cache is
        # written once and read on every fixture after, so adding a tool to OURS
        # registered it nowhere: the model's list came from a file written
        # before the tool existed. That failure is silent at every layer — the
        # server boots, 51 tools list, and the one that was just built is simply
        # absent. The key makes the cache invalidate itself.
        # A dependency upgrade must refresh names, schemas AND descriptions.
        # Hash source without importing the CAD kernel on a warm-cache boot.
        from importlib import metadata
        package = ROOT / "vendor_v10" / "build123d_mcp"
        digest = hashlib.sha256()
        if package.is_dir():
            for path in sorted(package.rglob("*.py")):
                digest.update(str(path.relative_to(package)).encode())
                digest.update(path.read_bytes())
        else:
            dist = metadata.distribution("build123d-mcp")
            digest.update(dist.version.encode())
            for path in sorted(dist.files or [], key=str):
                if str(path).startswith("build123d_mcp/") and str(path).endswith(".py"):
                    digest.update(str(path).encode())
                    digest.update(dist.locate_file(path).read_bytes())
        digest.update(json.dumps(OURS, sort_keys=True).encode())
        # Extracted dispatch, source and policy modules all affect this catalog.
        implementation = ROOT / "src" / "cadai" / "v11"
        for path in sorted(implementation.rglob("*.py")):
            digest.update(str(path.relative_to(implementation)).encode())
            digest.update(path.read_bytes())
        key = sorted(OURS) + ["v11-policy", "hobby" if getattr(self, "hobby", False) else "benchmark", digest.hexdigest()]
        if expected_cache and (cache.is_symlink() or not cache.is_file()):
            raise ValueError("declared board tool cache is missing or a symlink")
        if cache.exists():
            payload = cache.read_bytes()
            if expected_cache and hashlib.sha256(payload).hexdigest() != expected_cache:
                raise ValueError("declared board tool cache changed")
            try:
                d = json.loads(payload)
            except ValueError:
                d = None
            if isinstance(d, dict) and d.get("ours") == key:
                tools = d.get("tools")
                if not isinstance(tools, list) or any(not isinstance(tool, dict)
                        or not isinstance(tool.get("name"), str) for tool in tools):
                    raise ValueError("tool cache has a malformed catalog")
                names = [tool["name"] for tool in tools]
                if len(set(names)) != len(names):
                    raise ValueError("tool cache has repeated registrations")
                if not getattr(self, "hobby", False):
                    from cadai.v11.tool_policy import catalog_filter
                    if catalog_filter(names) != names:
                        raise ValueError("tool cache exposes a denied benchmark capability")
                self._cache_ready = True
                return tools
        if expected_cache:
            raise ValueError("declared board tool cache does not match the archived harness")
        out = []
        for name, t in self._bd_tools().items():
            out.append({"name": name,
                        "description": (t.description or "")[:4000],
                        "inputSchema": t.parameters or
                                       {"type": "object", "properties": {}}})
        have = {t["name"] for t in out}
        for name, spec in OURS.items():
            if name in have:          # his wins on a name clash
                continue
            out.append({"name": name, "description": spec["description"],
                        "inputSchema": spec["schema"]})
        from cadai.v11.tool_reports import TOOLS as report_tools
        for tool in out:
            if tool["name"] in report_tools:
                tool["description"] += (" Large replies retain statuses/counts but page verbose details through "
                    "full_report and read_tool_evidence. Omitted details are not successful checks; "
                    "read them when resolving an issue. Full replies remain in the native audit log.")
            if tool["name"] in ("execute", "execute_file"):
                tool["description"] = ("V11 defaults to no mutation execution deadline. "
                    "Use analyze(code=...) for algebra and read-only diagnostics; execute retains construction/mutation preconditions, including drawing gates. "
                    "Wait reports do not mean an operation failed; do not resend it. "
                    "Upstream timeout notes below apply only to a positive opt-in limit. "
                    "Successful diagnostic execute calls retain the geometry revision only when exact native content, named shapes and drawing metadata remain unchanged. Failures and unproved identity invalidate checks. "
                    + tool["description"])
            if tool["name"] == "bank_candidate":
                tool["description"] = ("Banking the declared output automatically checks all recorded features and sections on its private saved-STEP reimport. Read those current results before repeating live/saved checks. A checkpoint does not approve unresolved requirements, dimensions or edit preservation. " + tool["description"])
            if tool["name"] in ("record_features", "record_sections"):
                tool["description"] = ("Changed readings automatically verify a current banked STEP and return banked_verification. If it says pending_bank, bank the current candidate; use the saved checks before live diagnostics. Recording does not mark requirements checked or approve unknown evidence. " + tool["description"])
            if tool["name"] == "compare":
                tool["description"] = ("Read magnitude_method, warnings and detection resolution. "
                    "A mesh-estimate fallback or unchanged_elsewhere flag is not proof of protected "
                    "surface preservation. No detected region means no change above the detection floor. "
                    "Use compare_edit_material on the banked STEP and explicit target measurements "
                    "for the corresponding edit claims. " + tool["description"])
            if tool["name"] == "find_countersinks":
                tool["description"] = ("V11-owned, read-only recognition of supported internal "
                    "cone-to-cylinder flares. Uses native analytic parameters, complete circular "
                    "rims, actual shared minor-rim incidence on one valid solid and internal "
                    "material-side evidence, with unresolved contact from other selected "
                    "material solids kept unknown. Preserves location, inward axis, major/drill "
                    "diameters, included angle and depth. Read status, unknowns and error: "
                    "partial or unreadable geometry leaves recognition incomplete, including "
                    "any absence/count claim. Shallow lead-ins can have the same geometry; "
                    "fastener intent and drawing coverage require source readings. This finder "
                    "does not replace owned saved-STEP feature/section checks or the completion bar.")
        if not getattr(self, "hobby", False):
            from cadai.v11.tool_policy import catalog_filter
            exposed = set(catalog_filter([tool["name"] for tool in out]))
            out = [tool for tool in out if tool["name"] in exposed]
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=cache.parent,
                                             prefix="_v11_tools-", suffix=".tmp", delete=False) as fh:
                temporary = Path(fh.name)
                json.dump({"ours": key, "tools": out}, fh)
            os.replace(temporary, cache)
            self._cache_ready = True
        except Exception as e:
            log(f"tool cache was not prepared: {e}")
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        return out
