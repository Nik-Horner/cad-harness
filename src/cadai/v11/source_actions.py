"""Owned V11 source actions; source validators remain strict."""
from cadai.v11.common import *


class SourceActionsMixin:
    def _action_publish_verification(self, name, args):
        plan = self._reading_data(args, "plan", dict)
        stages = {"features": "record_features", "sections": "record_sections",
                  "dimensions": "record_dimensions", "requirements": "record_requirements",
                  "edit_preservation": "compare_edit_material"}
        if (not isinstance(plan, dict) or not plan or set(plan) - (set(stages) | {"reconcile"})
                or any(not isinstance(plan[key], dict) for key in stages if key in plan)):
            return {"error": "Supply a nonempty source plan with only the documented stage arguments."}
        if "reconcile" in plan and (not isinstance(plan["reconcile"], list) or not plan["reconcile"]
                or any(not isinstance(identity, str) or not identity.strip() for identity in plan["reconcile"])
                or len(set(plan["reconcile"])) != len(plan["reconcile"])):
            return {"error": "reconcile must explicitly list distinct existing requirement IDs."}
        completed, evidence = [], {}
        for key, tool in stages.items():
            if key not in plan:
                continue
            try:
                result = self._call_ours(tool, plan[key])
            except (OSError, ValueError, TypeError) as exc:
                result = {"error": str(exc)}
            evidence[key] = result
            if self._tool_error(result, tool):
                return {"error": "Verification plan stage failed: " + key, "failed_stage": key,
                        "completed_stages": completed, "stage_evidence": evidence,
                        "note": "Earlier source publications persist; repair only the failed stage. No geometry was repaired or requirement waived."}
            completed.append(key)
        if "reconcile" in plan:
            result = self._reconcile_requirements(plan["reconcile"])
            evidence["reconcile"] = result
            if result.get("error"):
                return {"error": "Source publication retained; reconciliation is unresolved.",
                        "failed_stage": "reconcile", "completed_stages": completed, "stage_evidence": evidence}
            completed.append("reconcile")
        return {"completed_stages": completed, "stage_evidence": evidence,
                "note": "Publication and explicit reconciliation use the existing strict checks. Call completion_status; this response does not approve completion."}


    def _action_record_requirements(self, name, args):
        return self._record_requirements(self._reading_data(args, "entries", list))


    def _action_reconcile_requirements(self, name, args):
        return self._reconcile_requirements(args.get("ids"))


    def _action_completion_status(self, name, args):
        return self._completion_status()


    def _action_verification_issues(self, name, args):
        return self._verification_issues(args)


    def _action_read_tool_evidence(self, name, args):
        from cadai.v11.tool_reports import read
        return read(self.work, args)


    def _action_verify_banked_features(self, name, args):
        return self._verify_features(probe_budget=args.get("probe_budget", 256),
                                     feature_id=args.get("feature_id"), banked=True)


    def _action_record_sections(self, name, args):
        return self._record_sections(args)


    def _action_verify_sections(self, name, args):
        return self._verify_sections(args.get("object_name", ""))


    def _action_verify_banked_sections(self, name, args):
        return self._verify_sections(banked=True)


    def _action_record_features(self, name, args):
        from cadai.v11.feature_inventory import reconcile, validate_correction
        from cadai.v11.feature_witness import validate_ledger
        from cadai.v11.reading_publication import PendingReadingPublication, publish
        from cadai.v11.session_state import input_fingerprints
        incoming = validate_ledger(self._reading_data(args, "ledger", dict))
        correction = validate_correction(args.get("correction"))
        pending = None
        try:
            self._check_feature_sources(incoming, correction)
            saved = self._read_feature_inventory()
        except PendingReadingPublication as exc:
            pending = exc.state
            saved = {key: value for key, value in pending.items() if key not in ("committed", "events")}
            self._progress_inputs = saved["inputs"]
        except (OSError, ValueError) as exc:
            return {"error": str(exc)}
        previous = getattr(self, "features", None)
        if pending is not None or previous is None:
            previous = saved["ledger"] if saved is not None else None
        elif previous is not None:
            if (saved is None or saved["ledger"] != previous
                    or saved["baseline_frame"] != getattr(self, "_baseline_frame", None)):
                return {"error": "Feature readings differ from this session; preserve the recorded inventory."}
            self._check_feature_sources(previous)
        ledger, delta = reconcile(previous, incoming,
                                  correction=correction, retire=args.get("retire", []))
        old_frame = saved["baseline_frame"] if saved is not None else getattr(self, "_baseline_frame", None)
        baseline_frame = args.get("baseline_frame", old_frame)
        if baseline_frame is not None and baseline_frame != ledger["frame"]:
            return {"error": "Protected points require baseline_frame equal to the ledger frame."}
        if previous is not None and old_frame is not None \
                and baseline_frame != old_frame and correction is None:
            return {"error": "Changing the protected baseline frame requires a drawing-sourced correction."}
        changed = delta["changed"] or baseline_frame != old_frame
        inputs = input_fingerprints(self.drawings, getattr(self, "input_step", None))
        if getattr(self, "_progress_inputs", None) is not None and inputs != self._progress_inputs:
            return {"error": "Declared inputs changed; feature readings cannot be reused."}
        saved = {"schema_version": 1, "inputs": inputs,
                 "ledger": ledger, "baseline_frame": baseline_frame}
        history_path = None
        if changed or pending is not None:
            record = {"previous": previous, "current": ledger, "changes": delta,
                      "correction": correction, "inputs": inputs, "baseline_frame_before": old_frame,
                      "baseline_frame_after": baseline_frame} if changed else None
            publication = publish(self.work, "feature", saved, record, pending=pending)
            if publication.get("error"):
                self.features, self._baseline_frame = ledger, baseline_frame
                return publication
            history_path = publication["history_file"]
        self.features = ledger
        self._baseline_frame = baseline_frame
        self._progress_inputs = inputs
        if changed or pending is not None:
            self._feature_checks = None
            self._banked_feature_checks = None
            self._requirement_epoch = time.time_ns()
        result = {"recorded": len(ledger["features"]),
                "members": sum(len(feature["members"]) for feature in ledger["features"]),
                "protected_points": len(ledger["protected_points"]),
                "changes": delta, "history_file": str(history_path) if history_path else None,
                "note": "Expectations are drawing readings. verify_features checks samples in this frame; it cannot repair an incorrect reading."}
        if changed or pending is not None:
            result["banked_verification"] = self._check_recorded_bank("feature")
        return result


    def _action_verify_features(self, name, args):
        return self._verify_features(args.get("object_name", ""), args.get("probe_budget", 256),
                                     args.get("feature_id"))


    def _action_list_drawings(self, name, args):
        return {"sheets": [{"sheet": i, "name": Path(path).name,
                            "path": str(Path(path).resolve()),
                            "read": i in self._read_sheets}
                           for i, path in enumerate(self.drawings, 1)]}
