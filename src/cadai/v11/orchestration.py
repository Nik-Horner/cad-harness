"""V11 orchestration: extracted native behavior with explicit responsibilities."""
from cadai.v11.common import *


class OrchestrationMixin:
    def _tool_state(self):
        state = {"geometry_revision": getattr(self, "_build_n", 0),
                 "banked_revision": getattr(self, "_banked_revision", None),
                 "reading_epoch": getattr(self, "_requirement_epoch", None),
                 "verification_session_epoch": getattr(self, "_verification_session_epoch", None)}
        for field in ("features", "sections", "dims", "_requirements"):
            value = getattr(self, field, None)
            state[field + "_sha256"] = hashlib.sha256(json.dumps(
                value, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()
        cache = getattr(self, "_verification_snapshot_cache", None)
        if cache is not None:
            state["verification_reuse"] = {"hits": cache.hits, "builds": cache.builds}
        try:
            path = self.work / "verification-bar.json"
            if path.is_symlink():
                raise ValueError("Verification bar must not be a symlink")
            bar = json.loads(path.read_text(encoding="utf-8"))
            state["completion"] = {key: bar.get(key) for key in ("passed", "reasons", "output_sha256")}
        except (OSError, ValueError, TypeError) as exc:
            state["completion_log_error"] = str(exc)
        return state


    def _workflow_status(self):
        from cadai.v11.verification_workflow import schedule_snapshot
        try:
            workflow = schedule_snapshot(self._verification_snapshot())
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            checkpoint = bool(getattr(self, "_banked_sha256", None) or (self.work / "bank-receipt.json").exists())
            workflow = {"phase": "publish" if checkpoint else "plan",
                "next_action": "Restore current source and saved evidence; no geometry mutation can replace missing proof.",
                "issue": str(exc)}
        if workflow["phase"] == "bank_repair" and getattr(self, "_workflow_bank_failure", None):
            workflow["bank_failure"] = self._workflow_bank_failure
        return workflow


    def _workflow_decision(self, name):
        from cadai.v11.tool_policy import permission
        workflow = self._workflow_status()
        return workflow, permission(workflow, name)


    def _record_tool(self, name, args, started, response, before=None, delivered=None):
        stamp = str(time.time_ns())
        content = []
        for i, block in enumerate(response.get("content", [])):
            saved = dict(block)
            if saved.get("type") in ("image", "audio") and saved.get("data"):
                raw = base64.b64decode(saved.pop("data"), validate=True)
                suffix = {"image/png": ".png", "image/jpeg": ".jpg",
                          "audio/wav": ".wav"}.get(saved.get("mimeType"), ".bin")
                path = self.work / "tool-images" / f"{stamp}-{i}{suffix}"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(raw)
                saved["artifact"] = str(path.relative_to(self.work))
                saved["sha256"] = hashlib.sha256(raw).hexdigest()
            content.append(saved)
        record = {"time_ns": stamp, "name": name, "arguments": args,
                  "elapsed_s": round(time.monotonic() - started, 4),
                  "response": {**response, "content": content}}
        after = self._tool_state()
        record.update(state_before=before, state_after=after,
                      state_changed=[key for key in after if before is None or before.get(key) != after[key]])
        if delivered is not None:
            record["delivery"] = {"native_bytes": len(json.dumps(response, ensure_ascii=False).encode()),
                                  "model_bytes": len(json.dumps(delivered, ensure_ascii=False).encode()),
                                  "compacted": delivered != response}
        if getattr(self, "_native_generation", None) is not None:
            record.update(generation=self._native_generation, pid=os.getpid(),
                          request_id=getattr(self, "_native_context", {}).get("request_id"))
        with (self.work / "tools.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")


    def handle(self, msg):
        m = msg.get("method")
        self._native_context = {"request_id": msg.get("id"),
                                "tool": (msg.get("params") or {}).get("name")}
        if m == "initialize":
            self.reset_session()   # no-op on the first initialize
            self._save_verification_bar({"passed": False, "reasons": ["Verify and bank this session's current candidate."]})
            return {"protocolVersion": PROTOCOL,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "cad-harness-v11", "version": "1"}}
        if m == "tools/list":
            (self.work / "tool-definitions.json").write_text(
                json.dumps(self.tools, indent=2), encoding="utf-8")
            if not getattr(self, "hobby", False):
                from cadai.v11.mcp_supervisor import atomic_json
                from cadai.v11.verification_workflow import offered_tools
                workflow = self._workflow_status()
                event = {"schema_version": 1, "time_ns": time.time_ns(), "request_id": msg.get("id"),
                         "tool": "tools/list", "allowed": True, "dispatched": False,
                         "before": workflow, "after": workflow, "state": self._tool_state(),
                         "offered_tools": offered_tools(workflow, [tool["name"] for tool in self.tools])}
                atomic_json(self.work / "verification-workflow.json", event)
            return {"tools": self.tools}
        if m == "tools/call":
            p = msg.get("params") or {}
            name = p.get("name")
            args = p.get("arguments") or {}
            started = time.monotonic()
            before = self._tool_state()
            self._native_banked_this_call = False
            self._execute_unchanged = False
            workflow, allowed = (None, True) if getattr(self, "hobby", False) else self._workflow_decision(name)
            if allowed and name in ("execute", "execute_file", "edit_feature", "restore_snapshot",
                        "import_cad_file", "load_input", "recover_candidate", "part_recipe", "record_features", "record_sections",
                        "compare_edit_material", "apply_defeature", "apply_fillet", "reset", "close_session",
                        "verify_features", "verify_banked_features", "verify_sections", "verify_banked_sections",
                        "record_requirements", "reconcile_requirements", "publish_verification", "analyze", "completion_status"):
                self._save_verification_bar({"passed": False, "reasons": ["Geometry changed or a check/operation was attempted; recheck and bank the candidate."]})
            dispatched = False
            try:
                if getattr(self, "_native_active", False):
                    self._native_check("before")
                dispatched = allowed
                r = self._call_allowed(name, args) if allowed else {
                    "error": "Verification workflow requires " + workflow["phase"] + " before " + str(name),
                    "workflow_blocked": True, "workflow": workflow,
                    "note": "No native operation was dispatched. Follow the current evidence queue; source publication does not require another drawing survey or rebuild."}
                if allowed and name in ("record_dimensions", "see_drawing", "load_input", "record_sections") \
                        and not self._tool_error(r, name):
                    from cadai.v11.session_state import input_fingerprints, save_progress
                    if getattr(self, "_progress_inputs", None) is None:
                        self._progress_inputs = input_fingerprints(self.drawings, self.input_step)
                    save_progress(self.work, self._progress_inputs, self.dims, self._read_sheets)
                if allowed and (self._execute_unchanged
                        or name in ("record_features", "record_dimensions") and not self._tool_error(r, name)
                        or name in ("bank_candidate", "export", "completion_status", "record_requirements", "reconcile_requirements",
                            "verify_features", "verify_banked_features", "verify_sections", "verify_banked_sections",
                            "record_sections", "compare_edit_material", "publish_verification")):
                    self._write_verification_bar()
                response = {"content": self.to_content(r)}
                if self._tool_error(r, name):
                    response["isError"] = True
            except MemoryError:
                # The job object refused an allocation. Do not serve on: the
                # session is wedged at the cap, and every byte past it fought
                # Windows for commit six bugchecks ago. Die alone, loudly.
                log(f"{name}: MemoryError at the "
                    f"{os.environ.get('HARNESS_MEM_CAP_GB', '12')} GB cap — "
                    "dying so Windows does not")
                os._exit(70)
            except Exception as e:
                log(f"{name} raised: {e}")
                response = {"content": [{"type": "text",
                                         "text": f"{type(e).__name__}: {e}\n"
                                                 + traceback.format_exc(limit=4)}],
                            "isError": True}
            finally:
                die_if_wedged(name)   # runs on the error path too
            if getattr(self, "_native_active", False) and not getattr(self, "_native_failed", None):
                try:
                    self._native_check("after")
                except MemoryError:
                    log(f"{name}: MemoryError during native runtime audit — dying alone")
                    os._exit(70)
                except Exception as e:
                    response = {"content": [{"type": "text", "text": str(e)}], "isError": True}
            if response.get("isError") and self._native_banked_this_call:
                self._banked_revision = None
                self._save_verification_bar({"passed": False, "reasons": [
                    "The banking request failed after writing a checkpoint. Recheck and bank successfully before completion."]})
            if workflow is not None:
                from cadai.v11.mcp_supervisor import atomic_json
                from cadai.v11.verification_workflow import REPAIRS
                if allowed and name in ("bank_candidate", "export"):
                    self._workflow_bank_failure = ("Native banking failed; inspect the complete tool error before repairing."
                                                   if response.get("isError") else None)
                elif allowed and name in REPAIRS:
                    self._workflow_bank_failure = None
                after_workflow = self._workflow_status()
                if after_workflow["phase"] == "bank_repair" and getattr(self, "_workflow_bank_failure", None):
                    after_workflow["bank_failure"] = self._workflow_bank_failure
                from cadai.v11.verification_workflow import offered_tools
                event = {"schema_version": 1, "time_ns": time.time_ns(), "request_id": msg.get("id"),
                         "tool": name, "allowed": allowed, "dispatched": dispatched, "before": workflow, "after": after_workflow,
                         "tool_error": bool(response.get("isError")), "state": self._tool_state()}
                event["offered_tools"] = offered_tools(after_workflow, [tool["name"] for tool in getattr(self, "tools", [])])
                with (self.work / "verification-workflow.jsonl").open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(event, ensure_ascii=False) + "\n")
                atomic_json(self.work / "verification-workflow.json", event)
            from cadai.v11.tool_reports import compact
            delivered = compact(self.work, name, response)
            if workflow is not None and (not allowed or workflow != after_workflow or name in ("completion_status", "publish_verification")):
                # Keep the full queue in the native log. A small routing hint is
                # delivered with this tool result, before the next model turn.
                hint = {key: after_workflow[key] for key in ("phase", "next_action")}
                hint["counts"] = {key: len(after_workflow.get(key, []))
                                  for key in ("missing", "contradicted", "unknown", "source_ambiguities")}
                delivered = {**delivered, "content": [*delivered["content"],
                    {"type": "text", "text": "VERIFICATION WORKFLOW " + json.dumps(hint, ensure_ascii=False)}]}
            self._record_tool(name, args, started, response, before, delivered)
            log(f"{name} {'error' if response.get('isError') else 'ok'}")
            return delivered
        if m == "ping":
            return {}
        return None if msg.get("id") is None else {}
