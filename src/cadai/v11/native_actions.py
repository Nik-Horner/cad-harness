"""Owned V11 native actions; source validators remain strict."""
from cadai.v11.common import *


class NativeActionsMixin:
    def _action_analyze(self, name, args):
        return self._analyze(args.get("code"))


    def _action_apply_defeature(self, name, args):
        return self._apply_defeature(args)


    def _action_apply_fillet(self, name, args):
        return self._apply_fillet(args)


    def _action_compare_edit_material(self, name, args):
        from cadai.v11.edit_preservation import compare, normalize_policy, policy_hash, revise_policy
        from cadai.v11.mcp_supervisor import atomic_json
        self._banked_edit_checks = None
        if self.mode != "edit" or not getattr(self, "_original_baseline", None):
            return {"error": "Load the declared edit input first; its private baseline is required."}
        policy = normalize_policy(args.get("frame"), args.get("regions"), args.get("volume_tolerance", 1e-6))
        policy_path = self.work / "edit-policy.json"
        if policy_path.is_symlink():
            return {"error": "Edit policy must not be a symlink."}
        previous = json.loads(policy_path.read_text(encoding="utf-8")) if policy_path.exists() else None
        change = revise_policy(previous, policy, args.get("correction"))
        sources = [region["source"] for region in policy["regions"]]
        if change["correction"]:
            sources.append(change["correction"]["source"])
        if any(source["sheet"] != "edit_instruction" and source["sheet"] > len(self.drawings)
               for source in sources):
            return {"error": "Region sources must refer to declared drawing sheets or edit_instruction."}
        self._requirement_inventory()
        evidence_dir = self.work / "edit-checks"
        if evidence_dir.is_symlink():
            raise ValueError("Edit evidence directory must not be a symlink")
        evidence_dir.mkdir(exist_ok=True)
        history_path = None
        if change["changed"]:
            history_path = evidence_dir / f"policy-{time.time_ns()}.json"
            with history_path.open("x", encoding="utf-8") as fh:
                json.dump(change, fh, indent=2)
            atomic_json(policy_path, policy)
            if previous is not None:
                self._requirement_epoch = time.time_ns()
                self._save_verification_bar({"passed": False, "reasons": [
                    "Intended edit regions, frame or tolerance changed; recheck requirements and saved-output preservation."]})
        candidate, digest = self._read_banked_shape()
        report = compare(self._original_baseline, candidate, policy["regions"],
                         frame=policy["frame"], volume_tolerance=policy["volume_tolerance_mm3"])
        report.update(output_sha256=digest, geometry_revision=getattr(self, "_build_n", 0),
                      session_epoch=self._requirement_epoch, policy_sha256=policy_hash(policy),
                      verification_context=self._witness_context("edit"),
                      baseline="<private declared input>", object_name="<banked STEP>")
        evidence_path = evidence_dir / f"{time.time_ns()}.json"
        with evidence_path.open("x", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2)
        atomic_json(self.work / "edit-checks.json", report)
        self._banked_edit_checks = report
        return dict(report, evidence_file=str(evidence_path),
                    policy_history_file=str(history_path) if history_path else None)


    def _action_inspect_geometry(self, name, args):
        from cadai.v11.geometry_inspection import inspect
        session = self.bd._resolve_session()._session
        object_name = args.get("object_name", "")
        source = args.get("source", "live")
        source_inputs = None
        if source not in ("live", "input"):
            return {"error": "source must be live or input"}
        if source == "input":
            from cadai.v11.session_state import input_fingerprints
            baseline_inputs = getattr(self, "_baseline_inputs", None)
            if object_name:
                return {"error": "Do not combine private input inspection with object_name"}
            if (self.mode != "edit" or getattr(self, "_original_baseline", None) is None
                    or not getattr(self, "_input_loaded", False) or baseline_inputs is None):
                return {"error": "Load the declared edit input before inspecting its private baseline"}
            if input_fingerprints(self.drawings, self.input_step) != baseline_inputs:
                return {"error": "Declared inputs changed; private baseline inspection is unresolved"}
            shape, source_inputs = self._original_baseline, baseline_inputs
        elif object_name:
            if object_name in session.namespace:
                shape = session.namespace[object_name]
            elif object_name in session.objects:
                shape = session.objects[object_name]
            else:
                return {"error": f"Unknown editable shape: {object_name}"}
        else:
            shape = session.current_shape
        report = inspect(shape, kind=args.get("kind", "summary"), offset=args.get("offset", 0),
                         limit=args.get("limit", 32), geometry_type=args.get("geometry_type"),
                         include_adjacency=args.get("include_adjacency", False))
        if shape is not None:
            from cadai.v11.defeature_trial import content_sha256
            try:
                report["native_content_sha256"] = content_sha256(shape)
            except MemoryError:
                raise
            except Exception as exc:
                report.update(native_content_sha256=None,
                              native_identity_issue=f"{type(exc).__name__}: {exc}")
        return dict(report, object_name="<private declared input>" if source == "input"
                    else object_name or "<current shape>", inspection_source=source, source_inputs=source_inputs,
                    geometry_revision=getattr(self, "_build_n", 0))


    def _action_recover_candidate(self, name, args):
        try:
            candidate, digest = self._read_banked_shape()
        except (OSError, ValueError) as e:
            return {"error": str(e)}
        valid = getattr(candidate, "is_valid", False)
        valid = valid() if callable(valid) else valid
        if (not valid or len(candidate.solids()) != 1
                or not math.isfinite(candidate.volume) or candidate.volume <= 0):
            return {"error": "Recovered candidate is not one valid positive-volume solid."}
        restored = self._restore_feature_inventory()
        if restored.get("error"):
            return restored
        restored = self._restore_section_inventory()
        if restored.get("error"):
            return restored
        if self.mode == "edit" and not getattr(self, "_input_loaded", False):
            loaded = self._call_ours("load_input", {})
            if isinstance(loaded, dict) and loaded.get("error"):
                return loaded
        session = self.bd._resolve_session()._session
        for binding in ("part", "result", "recovered"):
            session.release_object_name(binding)
            session.objects[binding] = candidate
            session.namespace[binding] = candidate
        session.current_shape = candidate
        session._shape_explicitly_set = True
        session.source_provenance = None
        self._defeature_failures = {}
        self._build_n = getattr(self, "_build_n", 0) + 1
        self._feature_checks = None
        self._banked_feature_checks = None
        self._section_checks = None
        self._banked_section_checks = None
        self.built_once = True
        self.looks_since_build = 0
        self._needs_recovery = False
        return {"recovered": "recovered", "namespace": ["part", "result", "recovered"],
                "output_sha256": digest,
                "note": "Geometry recovered. Construction variables are absent; recheck requirements and bank the current candidate."}


    def _action_load_input(self, name, args):
        if self.mode != "edit" or not self.input_step:
            return {"error": "This is not an editing task with a declared STEP."}
        if getattr(self, "_input_loaded", False):
            return {"loaded": "original", "note": "Already loaded. Use the "
                    "existing original object for comparison; do not discard edits."}
        from cadai.v11 import infrastructure_failure
        from cadai.v11.session_state import input_fingerprints
        try:
            baseline_inputs = input_fingerprints(self.drawings, self.input_step)
            r = self.bd.import_cad_file(str(Path(self.input_step).resolve()), name="original")
            session = self.bd._resolve_session()._session
            original = session.objects.get("original")
            if original is None:
                raise ValueError(f"The declared STEP did not load: {r}")
            part = deepcopy(original)
            baseline = deepcopy(original)
            if input_fingerprints(self.drawings, self.input_step) != baseline_inputs:
                raise ValueError("Declared inputs changed while loading the private baseline")
            infrastructure_failure.clear(self.work)
        except MemoryError:
            raise
        except Exception as e:
            reason = f"{type(e).__name__}: {e}"
            if not infrastructure_failure.reason(self.work):
                infrastructure_failure.record(self.work, "load_input", reason)
            return {"error": reason, "terminal_infrastructure_failure": True,
                    "note": "Mandatory baseline initialization failed. Preserve the checkpoint and report incomplete; repair the loader before continuing."}
        session.namespace["original"] = original
        session.namespace["part"] = part
        self._original_baseline = baseline
        self._baseline_inputs = baseline_inputs
        self._input_loaded = True
        self._build_n = getattr(self, "_build_n", 0) + 1
        return r
