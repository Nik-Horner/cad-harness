"""V11 runtime: extracted native behavior with explicit responsibilities."""
from cadai.v11.common import *


class RuntimeMixin:
    def __init__(self, recover_session=False):
        self.png = os.environ.get("HARNESS_PNG")
        declared_drawings = os.environ.get("HARNESS_DRAWINGS")
        self.drawings = json.loads(declared_drawings) if declared_drawings is not None else []
        if not isinstance(self.drawings, list) or any(
                not isinstance(p, str) for p in self.drawings):
            raise ValueError("HARNESS_DRAWINGS must be a JSON list of paths")
        if declared_drawings is None and self.png:
            self.drawings = [self.png]
        if declared_drawings is not None:
            self.png = self.drawings[0] if self.drawings else None
        self._read_sheets = set()
        self.input_step = os.environ.get("HARNESS_INPUT_STEP") or None
        self.out = os.environ.get("HARNESS_OUT")
        self.mode = os.environ.get("HARNESS_MODE", "gen")
        self.work = Path(os.environ.get("HARNESS_WORK")
                         or ROOT / "results" / "v11").resolve()
        self.work.mkdir(parents=True, exist_ok=True)
        self.dims = []
        self.features = None
        self._baseline_frame = None
        self._feature_checks = None
        self._banked_feature_checks = None
        self.sections = None
        self._section_checks = None
        self._banked_section_checks = None
        self._banked_edit_checks = None
        self._banked_sha256 = None
        self._original_baseline = None
        self._baseline_inputs = None
        self._requirement_epoch = time.time_ns()
        self._verification_session_epoch = self._requirement_epoch
        self._needs_recovery = recover_session and (self.work / "bank-receipt.json").exists()
        self._progress_inputs = None
        self._dimension_inputs = None
        pre = os.environ.get("HARNESS_DIMS")
        if pre and Path(pre).exists():
            # Same-run resume only. A dims.json from another fixture or
            # another tag is an answer sheet.
            try:
                src = Path(pre).resolve()
                work = self.work.resolve()
                if src != work / "dims.json" and work not in src.parents:
                    log(f"HARNESS_DIMS refused (outside work dir): {pre}")
                else:
                    self.dims = json.loads(src.read_text(encoding="utf-8"))
                    log(f"preloaded {len(self.dims)} dims from {pre}")
            except Exception as e:
                log(f"HARNESS_DIMS unreadable: {e}")
        if recover_session:
            from cadai.v11.session_state import input_fingerprints, restore_progress
            self._progress_inputs = input_fingerprints(self.drawings, self.input_step)
            self.dims, self._read_sheets = restore_progress(self.work, self._progress_inputs)
            restored = self._restore_feature_inventory()
            if restored.get("error"):
                raise ValueError(restored["error"])
            restored = self._restore_section_inventory()
            if restored.get("error"):
                raise ValueError(restored["error"])
        restored = self._restore_dimension_inventory()
        if restored.get("error"):
            raise ValueError(restored["error"])
        self.looks = 0
        self._bd = None
        self.hobby = os.environ.get("HARNESS_FIXTURE") == "hobby"
        self.tools = [t for t in self._build_tools()
                      if (self.hobby or t["name"] not in HOBBY_ONLY)
                      and (self.mode != "edit" or t["name"] != "execute_file")]
        log(f"{len(self.tools)} tools | png={self.png} | out={self.out} | "
            f"mode={self.mode}")


    def _native_failure(self, error):
        from cadai.v11 import infrastructure_failure
        from cadai.v11.native_runtime import NativeRuntimeError
        detail = f"{type(error).__name__}: {error}"
        self._native_failed = detail
        try:
            infrastructure_failure.record(self.work, "native_runtime", detail)
            self._save_verification_bar({"passed": False, "reasons": [
                "Native runtime provenance failed. Preserve the checkpoint and report this draw incomplete."]})
        except MemoryError:
            raise
        except Exception as audit_error:
            log(f"Cannot persist native runtime failure: {audit_error}")
            # The supervisor treats this code as terminal even if disk failed.
            raise SystemExit(72) from audit_error
        raise NativeRuntimeError(detail) from error


    def _native_prepare(self):
        if getattr(self, "_native_expected", None) is not None:
            return
        from cadai.v11.native_runtime import validate_expected
        from cadai.v11.runtime_evidence import prepare_expected
        try:
            declaration = os.environ.get("HARNESS_NATIVE_EXPECTED")
            path = self.work / "native-runtime-expected.json"
            if declaration:
                if Path(declaration) != path or path.is_symlink():
                    raise ValueError("native runtime declaration must be this run's expected artifact")
                expected = json.loads(path.read_text(encoding="utf-8"))
                validate_expected(expected)
            else:
                expected = prepare_expected(self.work)
            generation = int(os.environ.get("V11_KERNEL_GENERATION", "1"))
            if generation < 1:
                raise ValueError("native runtime worker generation must be positive")
            self._native_expected = expected
            self._native_generation = generation
        except MemoryError:
            raise
        except Exception as error:
            self._native_failure(error)


    def _native_check(self, phase, output_sha256=None):
        if getattr(self, "_native_expected", None) is None:
            return None
        from cadai.v11.native_runtime import capture
        try:
            if getattr(self, "_native_failed", None):
                raise ValueError(self._native_failed)
            receipt = capture(self._native_expected, self._native_generation)
            context = getattr(self, "_native_context", {})
            receipt.update(phase=phase, time_ns=time.time_ns(),
                           request_id=context.get("request_id"), tool=context.get("tool"))
            if output_sha256 is not None:
                receipt["output_sha256"] = output_sha256
            path = self.work / "native-runtime.jsonl"
            if path.is_symlink():
                raise ValueError("native runtime evidence must not be a symlink")
            with path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(receipt, sort_keys=True) + "\n")
            return receipt
        except MemoryError:
            raise
        except Exception as error:
            self._native_failure(error)


    def _make_session(self):
        from cadai.v11.ocp_compat import install_shape_list_alias
        install_shape_list_alias()
        from build123d_mcp.worker import InProcessSession
        from build123d_mcp import session as native_session
        from build123d_mcp.tools.recognizers import countersink as native_countersink
        timeout = int(os.environ.get("HARNESS_EXEC_TIMEOUT", "0"))
        if timeout < 0:
            raise ValueError("HARNESS_EXEC_TIMEOUT must be nonnegative; zero disables the execution deadline")
        if timeout == 0 and not getattr(native_session, "CADAI_NO_EXEC_DEADLINE", False):
            raise RuntimeError("V11 requires the pinned no-deadline MCP patch; run infra/bootstrap_v10.sh")
        if getattr(native_countersink, "CADAI_NATIVE_COUNTERSINKS", None) is not True:
            raise RuntimeError("V11 requires the pinned countersink MCP patch; run infra/bootstrap_v10.sh")
        # InProcessSession, not WorkerSession: the worker is a subprocess and
        # the sandbox will not let it start.
        session = InProcessSession(
            library_path=None, allow_all_imports=False,
            extra_allowed_imports=set(),
            exec_timeout=timeout,
            no_sandbox=False)
        self._native_active = True
        self._native_check("session")
        return session


    @property
    def bd(self):
        # Imported lazily: pulling in the CAD kernel at boot took startup to
        # 4.6 s and the CLI opened the session before the server registered,
        # leaving a whole run with no tools and no error.
        if self._bd is None:
            self._native_prepare()
            from build123d_mcp import server as S
            # HIS TOOLS NEED A SESSION SINGLETON, AND cli.main() IS THE ONLY
            # THING THAT NORMALLY SETS IT.
            #
            # Calling tool.fn directly skips the CLI, so every one of them died
            # on "NameError: name '_session' is not defined" — registered,
            # listed, and unusable. configure() is the one line cli.main() runs
            # that matters here.
            S.configure(self._make_session())
            S.register_experimental_tools()
            self._bd = S
        return self._bd


    def reset_session(self):
        # FIXTURE BOUNDARY = a fresh `initialize`. One process per fixture is
        # the normal shape, but when a server outlives a run, the old session's
        # namespace still owns every solid, mesh and render the last fixture
        # built — the pile that reached 50+ GB of commit. Replace the session
        # outright; chasing references inside it is not worth trusting.
        if self._bd is None:
            return
        self._bd.configure(self._make_session())
        self._defeature_failures = {}
        self._input_loaded = False
        self._original_baseline = None
        self._baseline_inputs = None
        self._feature_checks = None
        self._banked_feature_checks = None
        self._section_checks = None
        self._banked_section_checks = None
        self._banked_edit_checks = None
        self._banked_sha256 = None
        self._banked_revision = None
        self._requirement_epoch = time.time_ns()
        self._verification_session_epoch = self._requirement_epoch
        self._needs_recovery = (self.work / "bank-receipt.json").exists()
        self._build_n = getattr(self, "_build_n", 0) + 1
        self.looks_since_build = 0
        self.built_once = False
        gc.collect()
        log("new run: session replaced, garbage collected")


    def _bd_tools(self):
        return {t.name: t for t in self.bd.mcp._tool_manager.list_tools()}


    def _analyze(self, code):
        if not isinstance(code, str) or not code.strip():
            return {"error": "Supply nonempty analysis code."}
        tools = self._bd_tools()
        before = self._execution_identity(allow_empty=True)
        if before is None:
            return {"error": "Analysis requires provable native state identity; preserve the checkpoint and resolve the unsupported session state."}
        revision = getattr(self, "_build_n", 0)
        self._build_n = revision + 1
        result = tools["execute"].fn(code=code)
        if self._tool_error(result, "execute") or self._execution_identity(allow_empty=True) != before:
            return {"error": "Analysis failed or changed native state. Revision invalidated; saved checks are stale. Preserve the checkpoint and inspect/recover before continuing.",
                    "execution_result": result}
        self._build_n = revision
        self._execute_unchanged = True
        return result


    def _execution_identity(self, *, allow_empty=False):
        from cadai.v11.execution_identity import capture
        if self._bd is None or getattr(self, "hobby", False):
            # Hobby execution also owns a hidden editable recipe/tree; a native
            # solid identity alone cannot retain that construction provenance.
            return None
        try:
            return capture(self._bd._resolve_session()._session, allow_empty=allow_empty)
        except MemoryError:
            raise
        except Exception:
            return None


    def _read_banked_shape(self):
        output = Path(self.out) if self.out else None
        receipt_path = self.work / "bank-receipt.json"
        if (output is None or not output.is_file() or output.is_symlink()
                or not receipt_path.is_file() or receipt_path.is_symlink()):
            raise ValueError("No banked output and receipt in this run")
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        data = output.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if (receipt.get("output_path") != str(output.resolve())
                or receipt.get("sha256") != digest):
            raise ValueError("The saved STEP differs from the banking receipt")
        # Recovery and saved-output checks can be the first native request.
        # Declare and attest this worker before import_step does native work.
        self.bd
        # Reimport exactly the hashed bytes, even if the public output changes.
        with tempfile.NamedTemporaryFile(dir=self.work, prefix="banked-check-",
                                         suffix=".step", delete=False) as fh:
            temporary = Path(fh.name)
            fh.write(data)
        try:
            from build123d import import_step
            shape = import_step(str(temporary))
        finally:
            temporary.unlink(missing_ok=True)
        return shape, digest
