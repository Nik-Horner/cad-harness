"""Native dispatch, checkpointing and saved checks under one workflow policy.

Source interpretation belongs to owned commands. This layer does not repeat
legacy inspection budgets, once-only coaching gates or full callout echoes.
"""
from cadai.v11.common import *
from cadai.v11.action_registry import ACTIONS


class ToolDispatchMixin:
    def _call_ours(self, name, args):
        action = ACTIONS.get(name)
        return getattr(self, action)(name, args) if action else self._call_drawing(name, args)

    def _checked_paths(self, name, args):
        write_paths = {"prepare_drawing": ("output_dir", "drawing_regions"),
            "crop_drawing": ("output_path", "drawing_crop.png"), "render_drawing": ("save_to", ""),
            "render_view": ("save_to", ""), "script": ("save_to", ""),
            "save_drawing_annotations": ("svg_path", ""), "export": ("filename", ""),
            "bank_candidate": ("filename", "")}
        if name in write_paths:
            key, default = write_paths[name]
            value = args.get(key) or default
            if value:
                path = Path(value)
                path = (path if path.is_absolute() else self.work / path).resolve()
                if self.work.resolve() not in path.parents:
                    raise ValueError("Write artifacts only in this run directory.")
                if self.out and path == Path(self.out).resolve() and name not in ("export", "bank_candidate"):
                    raise ValueError("The scored output is reserved for bank_candidate.")
                args = {**args, key: str(path)}
        read_paths = {"execute_file": "path", "verify_spec": "spec_path", "inspect_drawing": "svg_path",
            "lint_drawing": "svg_path", "render_drawing": "svg_path", "prepare_drawing": "image_path",
            "crop_drawing": "image_path"}
        key = read_paths.get(name)
        if key and args.get(key):
            path = Path(args[key])
            path = (path if path.is_absolute() else self.work / path).resolve()
            declared = {Path(p).resolve() for p in self.drawings}
            if self.input_step:
                declared.add(Path(self.input_step).resolve())
            if path not in declared and self.work.resolve() not in path.parents:
                raise ValueError("Read only declared inputs or artifacts in this run directory.")
            args = {**args, key: str(path)}
        return args, read_paths

    def _dispatch_native(self, name, args, read_paths):
        tool = self._bd_tools().get(name)
        if tool is None:
            return {"error": f"Unknown native tool {name}"}
        key = "path" if name == "import_cad_file" else read_paths.get(name)
        source = args.get(key) if key else None
        declared = {Path(path).resolve() for path in self.drawings}
        if self.input_step:
            declared.add(Path(self.input_step).resolve())
        if source and Path(source).resolve() in declared:
            from build123d_mcp.tools._paths import _root_var
            token = _root_var.set(str(Path(source).resolve()))
            try:
                return tool.fn(**args)
            finally:
                _root_var.reset(token)
        return tool.fn(**args)

    def _bank_receipt(self):
        from cadai.v11.mcp_supervisor import atomic_json
        from cadai.v11.native_runtime import fingerprint
        self._banked_revision = getattr(self, "_build_n", 0)
        receipt = {"output_path": str(Path(self.out).resolve()),
                   "sha256": hashlib.sha256(Path(self.out).read_bytes()).hexdigest()}
        native = self._native_check("bank", receipt["sha256"])
        if native is not None:
            receipt["native_runtime"] = {"generation": native["generation"], "pid": native["pid"],
                "expected_sha256": native["expected_sha256"], "receipt_sha256": fingerprint(native)}
        self._banked_sha256 = receipt["sha256"]
        self._banked_feature_checks = None
        self._banked_section_checks = None
        self._banked_edit_checks = None
        atomic_json(self.work / "bank-receipt.json", receipt)
        self._native_banked_this_call = native is not None

    @staticmethod
    def _export_report(result):
        if isinstance(result, dict):
            return dict(result)
        if isinstance(result, str):
            try:
                decoded = json.loads(result)
                if isinstance(decoded, dict):
                    return decoded
            except ValueError:
                pass
        return {"export_report": result}

    def _check_export(self, result, args, writes_output):
        report = self._export_report(result)
        if getattr(self, "features", None):
            report["feature_witnesses"] = self._verify_features(args.get("object_name", ""),
                probe_budget=512, banked=writes_output)
        if getattr(self, "sections", None) and self.sections["sections"]:
            report["section_witnesses"] = self._verify_sections(args.get("object_name", ""), banked=writes_output)
        report["requirements"] = self._completion_status()
        return report

    def call(self, name, args):
        if not getattr(self, "hobby", False):
            workflow, allowed = self._workflow_decision(name)
            if not allowed:
                return {"error": f"Current workflow requires {workflow['phase']} before {name}",
                        "workflow_blocked": True, "workflow": workflow}
        return self._call_allowed(name, args)

    def _call_allowed(self, name, args):
        # handle() already evaluated the same policy before its native audit.
        # Direct calls retain the wrapper above; no extra source hashing here.
        if getattr(self, "_needs_recovery", False) and name in (
                "execute", "execute_file", "edit_feature", "bank_candidate", "export", "apply_defeature", "apply_fillet"):
            return {"error": "Recover this run's checkpoint before construction or banking."}
        if name == "execute_file" and self.mode == "edit":
            return {"error": "Use execute for incremental editing; preserve the original baseline."}
        if name == "execute_file":
            path = Path(args.get("path") or "")
            path = (path if path.is_absolute() else self.work / path).resolve()
            if self.work.resolve() not in path.parents or not path.is_file():
                return {"error": "Execute only a source file written in this run directory."}
            leak = self._refuse_file_load(path.read_text(encoding="utf-8"))
            if leak:
                return leak
        try:
            args, read_paths = self._checked_paths(name, args)
        except ValueError as exc:
            return {"error": str(exc)}
        if name == "edit_feature" and self.mode == "edit":
            if args.get("result_name") == "original":
                return {"error": "Preserve original; use a separate result_name."}
            if not args.get("result_name"):
                objects = self.bd._resolve_session()._session.objects
                index = getattr(self, "_build_n", 0) + 1
                while f"candidate_{index}" in objects:
                    index += 1
                args = {**args, "result_name": f"candidate_{index}"}
        effective_step = None
        if name in ("export", "bank_candidate") and args.get("filename"):
            formats = [fmt.strip().lower() for fmt in str(args.get("format", "step")).split(",")]
            if name == "bank_candidate" or "step" in formats:
                effective_step = args["filename"]
                if not effective_step.lower().endswith((".step", ".stp")):
                    effective_step += ".step"
                if name == "bank_candidate":
                    args = {**args, "filename": effective_step}
        writes_output = bool(self.out and effective_step and Path(effective_step).resolve() == Path(self.out).resolve())
        if name == "export" and not getattr(self, "hobby", False) and writes_output:
            if str(args.get("format", "step")).strip().lower() != "step":
                return {"error": "Bank the scored STEP with bank_candidate; export diagnostics separately."}
            name, args = "bank_candidate", {"filename": effective_step, "object_name": args.get("object_name", "")}
        is_export = name in ("export", "bank_candidate") and effective_step is not None
        if is_export and getattr(self, "hobby", False) and getattr(self, "_recipe_n", None) != getattr(self, "_build_n", 0):
            return {"error": "Build the current part through part_recipe before exporting its real editable FreeCAD tree."}
        if name in OURS:
            return self._call_ours(name, args)
        execution_before, execution_revision = None, getattr(self, "_build_n", 0)
        if name in ("execute", "execute_file", "edit_feature", "restore_snapshot",
                    "import_cad_file", "load_part", "reset", "close_session", "destroy_session"):
            if name == "execute":
                leak = self._refuse_file_load(args.get("code") or "")
                if leak:
                    return leak
                execution_before = self._execution_identity()
            self._build_n = execution_revision + 1
            self.built_once = True
            self.looks_since_build = 0
        if name in ("reset", "close_session", "destroy_session"):
            self._defeature_failures = {}
            self._input_loaded = False
            self._original_baseline = None
            self._baseline_inputs = None
            self._feature_checks = None
            self._banked_feature_checks = None
            self._section_checks = None
            self._banked_section_checks = None
            self._banked_edit_checks = None
            self._banked_revision = None
            self._banked_sha256 = None
            self._requirement_epoch = time.time_ns()
            self._verification_session_epoch = self._requirement_epoch
            self._needs_recovery = (self.work / "bank-receipt.json").exists()
        self._calls = getattr(self, "_calls", 0) + 1
        result = self._dispatch_native(name, args, read_paths)
        if name == "execute" and execution_before is not None and not self._tool_error(result, name):
            if self._execution_identity() == execution_before:
                self._build_n = execution_revision
                self._execute_unchanged = True
        if name in ("prepare_drawing", "crop_drawing"):
            result = self._drawing_image(name, args, result)
        if name == "bank_candidate":
            payload = result if isinstance(result, dict) else json.loads(result)
            if not payload.get("banked"):
                return result
            if writes_output:
                self._bank_receipt()
        if is_export and not self._tool_error(result, name):
            return self._check_export(result, args, writes_output)
        return result
