"""V11 native operations: extracted native behavior with explicit responsibilities."""
from cadai.v11.common import *


class NativeOperationsMixin:
    @staticmethod
    def _refuse_file_load(code):
        """Execute builds solids. It must not open another fixture's STEP."""
        if not code or not isinstance(code, str):
            return None
        import ast
        try:
            tree = ast.parse(code)
        except SyntaxError:
            return None
        load = {"import_step", "import_brep", "import_stl", "import_svg",
                "load", "read_step"}
        for node in ast.walk(tree):
            name = node.id if isinstance(node, ast.Name) else (
                node.attr if isinstance(node, ast.Attribute) else "")
            imported = (any(alias.name in load for alias in node.names)
                        if isinstance(node, ast.ImportFrom) else False)
            if name in load or imported:
                return {"error":
                        "CLEAN ROOM — execute builds from code. Use "
                        "load_input() for the declared editing STEP; disk "
                        "geometry loaders, including aliases, are refused."}
        return None


    def _part_recipe(self, args):
        from cadai import freecad as fc
        from cadai.doc.model import DocError, normalize_document
        try:
            recipe = normalize_document(args.get("recipe") or {})
        except DocError as e:
            return {"error": f"recipe: {e}"}
        if not fc.available():
            return {"error": "FreeCAD is not installed on this host"}
        fcstd = self.work / "part.FCStd"
        try:
            r = fc.create(recipe, fcstd, self.work / "_fc_out")
        except fc.FreeCADError as e:
            return {"error": f"FreeCAD: {e}"}
        breps = list(((r.get("exports") or {}).get("brep") or {}).values())
        if not breps:
            return {"error": "FreeCAD built nothing solid",
                    "errors": r.get("errors")}
        (self.work / "recipe.json").write_text(
            json.dumps(recipe, indent=1), encoding="utf-8")
        # Load through his execute directly: this is our own fresh build,
        # not a file the model picked (the clean-room refusal is for that).
        # BREP is OpenCascade's native format — exact, no STEP translation.
        code = ("from build123d import import_brep, Compound\n"
                f"_parts = [import_brep(p) for p in {breps!r}]\n"
                "result = _parts[0] if len(_parts) == 1 else Compound(_parts)\n")
        t = self._bd_tools().get("execute")
        loaded = t.fn(code=code) if t else {"error": "no execute tool"}
        self._build_n = getattr(self, "_build_n", 0) + 1
        self._recipe_n = self._build_n
        self.built_once = True
        self.looks_since_build = 0
        tree = r.get("tree") or {}
        return {"built": True, "fcstd": str(fcstd),
                "feature_errors": r.get("errors") or {},
                "bodies": [{"label": b["label"], "size_mm": b["size_mm"],
                            "steps": [f"{f['label']}: {f['summary']}"
                                      + (f" [{f['status']}: {f['message']}]"
                                         if f["status"] != "ok" else "")
                                      for f in b["features"]]}
                           for b in tree.get("bodies", [])],
                "session": loaded if isinstance(loaded, dict) else str(loaded)[:400]}


    def _apply_defeature(self, args):
        from cadai.v11.defeature_trial import normalize_trial_selector, prepare, run

        self._build_n = getattr(self, "_build_n", 0) + 1
        self.looks_since_build, self.built_once = 0, True
        self._feature_checks = self._banked_feature_checks = None
        self._section_checks = self._banked_section_checks = None
        self._banked_revision = None
        self._save_verification_bar({"passed": False, "reasons": [
            "A native face-removal trial was attempted; recheck and bank the current candidate."]})
        try:
            if "surface_type" not in args and not {"face_indices", "native_content_sha256"} <= set(args):
                raise ValueError("Select surface_type or exact face_indices with native_content_sha256")
            selector = normalize_trial_selector(args)
            session = self.bd._resolve_session()._session
            name = selector["var"]
            if name in session.namespace:
                shape = session.namespace[name]
            elif name in session.objects:
                shape = session.objects[name]
            else:
                raise ValueError(f"Unknown editable shape: {name}")
            prepared = prepare(shape, selector)
        except (TypeError, ValueError, AttributeError) as exc:
            return {"error": str(exc), "committed": False, "native_call_executed": False}
        failures = getattr(self, "_defeature_failures", None)
        if failures is None:
            failures = self._defeature_failures = {}
        evidence_dir = self.work / "defeature-trials"
        if evidence_dir.is_symlink():
            raise ValueError("Native trial evidence directory must not be a symlink")
        evidence_dir.mkdir(exist_ok=True)
        if prepared.key in failures:
            prior = failures[prepared.key]
            path = Path(prior["evidence_file"])
            if path.is_symlink() or not path.is_file() \
                    or hashlib.sha256(path.read_bytes()).hexdigest() != prior["evidence_sha256"]:
                return {"error": "Prior native trial evidence changed or is missing; failure reuse is unresolved.",
                        "committed": False, "native_call_executed": False}
            return dict(prior, cached_failure=True, native_call_executed=False,
                        previous_selector=prior["selector"], selector=selector,
                        geometry_revision=self._build_n)
        candidate, report, reusable = run(prepared)
        report["geometry_revision"] = self._build_n
        if not report["input_preserved"]:
            # Native mutation cannot be undone by restoring Python bindings.
            # Discard every alias before any further edit or export can use it.
            candidate, reusable, session, failures = None, False, None, None
            self._needs_recovery = True
            try:
                self.reset_session()
            except MemoryError:
                raise
            except Exception as exc:
                log(f"untrusted native source could not be discarded: {exc}")
                os._exit(71)
            report.update(session_replaced=True, session_revision=self._build_n,
                          recovery_required=self._needs_recovery,
                          next_action="recover_candidate" if self._needs_recovery else (
                              "load_input" if self.mode == "edit" else "execute"))
        path = evidence_dir / f"{time.time_ns()}.json"
        data = json.dumps(report, sort_keys=True, indent=2, allow_nan=False).encode()
        with path.open("xb") as fh:
            fh.write(data)
        report.update(evidence_file=str(path), evidence_sha256=hashlib.sha256(data).hexdigest())
        if reusable:
            # Bounded evidence memory is not a retry limit; evicted failures
            # receive a new trial. Never retain native shapes in this cache.
            if len(failures) >= 128:
                failures.pop(next(iter(failures)))
            failures[prepared.key] = dict(report)
        if candidate is not None:
            self._publish_native_candidate(session, name, candidate, report, path)
        return report


    @staticmethod
    def _publish_native_candidate(session, name, candidate, report, path):
        from cadai.v11.mcp_supervisor import atomic_json
        objects_before, groups_before = dict(session.objects), dict(session.object_groups)
        namespace_before = dict(session.namespace)
        current_before, explicit_before = session.current_shape, session._shape_explicitly_set
        provenance_before = session.source_provenance
        try:
            # Mirror trusted show registration without invoking a mutable
            # namespace function. Execution and exports use both bindings.
            for binding in dict.fromkeys((name, "result")):
                session.release_object_name(binding)
                session.objects[binding] = candidate
                session.namespace[binding] = candidate
            session.current_shape, session._shape_explicitly_set = candidate, True
            session.source_provenance = None
            report["committed"] = True
            final = {key: value for key, value in report.items()
                     if key not in ("evidence_file", "evidence_sha256")}
            # Match atomic_json's encoding before its final write; no later
            # file read can roll geometry back after commitment.
            final_data = json.dumps(final, allow_nan=False).encode()
            report["evidence_sha256"] = hashlib.sha256(final_data).hexdigest()
            atomic_json(path, final)
        except Exception:
            session.namespace.clear()
            session.namespace.update(namespace_before)
            session.objects.clear()
            session.objects.update(objects_before)
            session.object_groups.clear()
            session.object_groups.update(groups_before)
            session.current_shape, session._shape_explicitly_set = current_before, explicit_before
            session.source_provenance = provenance_before
            raise


    def _apply_fillet(self, args):
        from cadai.v11.fillet_trial import prepare, run
        from cadai.v11.defeaturing import normalize_selector
        from cadai.v11.section_witness import validate_ledger
        from cadai.v11.mcp_supervisor import atomic_json

        self._build_n = getattr(self, "_build_n", 0) + 1
        self.looks_since_build, self.built_once = 0, True
        self._feature_checks = self._banked_feature_checks = None
        self._section_checks = self._banked_section_checks = None
        self._banked_revision = None
        self._save_verification_bar({"passed": False, "reasons": [
            "A native fillet trial was attempted; recheck and bank the current candidate."]})
        try:
            if set(args) - {"var", "radius", "edge_indices", "native_content_sha256", "section_ids"}:
                raise ValueError("Unsupported fillet argument")
            name = normalize_selector(var=args.get("var", "part"))["var"]
            ids = args.get("section_ids")
            if (not isinstance(ids, list) or not ids
                    or any(not isinstance(item, str) or not item.strip() for item in ids)
                    or len(set(ids)) != len(ids)):
                raise ValueError("section_ids must name distinct recorded sections")
            ledger = validate_ledger(getattr(self, "sections", None))
            self._check_section_sources(ledger)
            saved = self._read_section_inventory()
            if saved is None or saved["ledger"] != ledger:
                raise ValueError("Recorded section inventory differs from this session or declared inputs")
            selected = {section["id"]: section for section in ledger["sections"]}
            if any(identity not in selected for identity in ids):
                raise ValueError("section_ids must refer to recorded drawing/edit expectations")
            ledger = dict(ledger, sections=[selected[identity] for identity in ids])
            session = self.bd._resolve_session()._session
            if name in session.namespace:
                shape = session.namespace[name]
            elif name in session.objects:
                shape = session.objects[name]
            else:
                raise ValueError(f"Unknown editable shape: {name}")
            prepared = prepare(shape, args.get("radius"), args.get("edge_indices"),
                               args.get("native_content_sha256"))
        except (OSError, TypeError, ValueError, AttributeError) as exc:
            return {"error": str(exc), "committed": False, "native_call_executed": False}
        evidence_dir = self.work / "fillet-trials"
        if evidence_dir.is_symlink():
            raise ValueError("Native trial evidence directory must not be a symlink")
        evidence_dir.mkdir(exist_ok=True)
        candidate, report = run(prepared, ledger)
        report.update(geometry_revision=self._build_n, section_ids=ids,
                      section_ledger_sha256=self._section_ledger_hash())
        if report.get("source_preserved") is not True:
            candidate, session = None, None
            report.update(status="unknown", error="Native source preservation is unresolved; this session must not be reused.")
            self._needs_recovery = True
            try:
                self.reset_session()
            except MemoryError:
                raise
            except Exception as exc:
                log(f"untrusted native source could not be discarded: {exc}")
                os._exit(71)
            report.update(session_replaced=True, session_revision=self._build_n,
                          recovery_required=self._needs_recovery,
                          next_action="recover_candidate" if self._needs_recovery else (
                              "load_input" if self.mode == "edit" else "execute"))
        if report.get("status") != "consistent":
            candidate = None
        path = evidence_dir / f"{time.time_ns()}.json"
        atomic_json(path, report)
        data = json.dumps(report, allow_nan=False).encode()
        report.update(evidence_file=str(path), evidence_sha256=hashlib.sha256(data).hexdigest())
        if candidate is not None:
            self._publish_native_candidate(session, name, candidate, report, path)
        return report
