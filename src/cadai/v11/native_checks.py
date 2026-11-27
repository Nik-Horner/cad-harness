"""V11 native checks: extracted native behavior with explicit responsibilities."""
from cadai.v11.common import *


class NativeChecksMixin:
    def _verify_sections(self, object_name="", banked=False):
        from cadai.v11.section_witness import evaluate
        from cadai.v11.mcp_supervisor import atomic_json
        ledger = getattr(self, "sections", None)
        self._section_checks = None
        if banked:
            self._banked_section_checks = None
        try:
            saved = self._read_section_inventory()
            if saved is not None and saved["ledger"] != ledger:
                raise ValueError("Restore the recorded section inventory before checking")
        except (OSError, ValueError) as exc:
            return {"status": "unknown", "reason": str(exc)}
        if ledger is None or not ledger["sections"]:
            return {"status": "unknown", "reason": "Record drawing-derived section expectations first."}
        output_hash = None
        if banked:
            self._banked_section_checks = None
            try:
                shape, output_hash = self._read_banked_shape()
            except MemoryError:
                raise
            except Exception as exc:
                return {"status": "unknown", "reason": f"Cannot check the banked STEP: {type(exc).__name__}: {exc}"}
        else:
            session = self.bd._resolve_session()._session
            if object_name and object_name not in session.objects:
                return {"status": "unknown", "reason": f"Unknown registered object: {object_name}"}
            shape = session.objects[object_name] if object_name else session.current_shape
        report = evaluate(shape, ledger)
        report.update(geometry_revision=getattr(self, "_build_n", 0),
                      session_epoch=self._requirement_epoch, ledger_sha256=self._section_ledger_hash(),
                      verification_context=self._witness_context("section"),
                      object_name="<banked STEP>" if banked else object_name or "<current shape>",
                      scope={"all_sections": True, "recorded_sections": len(ledger["sections"])})
        if banked:
            report["output_sha256"] = output_hash
        evidence_dir = self.work / "section-checks"
        if evidence_dir.is_symlink():
            raise ValueError("Section evidence directory must not be a symlink")
        evidence_dir.mkdir(exist_ok=True)
        evidence_path = evidence_dir / f"{time.time_ns()}.json"
        with evidence_path.open("x", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2)
        atomic_json(self.work / ("section-checks.json" if banked else "section-live-checks.json"), report)
        self._section_checks = report
        if banked:
            self._banked_section_checks = report
        response = dict(report)
        response["evidence_file"] = str(evidence_path)
        response["repair_details"] = "Use verification_issues() for source expectations, observed saved-bank section curves/joins and paginated repair examples. Live checks cannot approve the saved STEP."
        return response


    def _verify_features(self, object_name="", probe_budget=256, feature_id=None, banked=False):
        from cadai.v11.feature_witness import evaluate, evaluate_inventory
        self._feature_checks = None
        if banked:
            self._banked_feature_checks = None
        ledger = getattr(self, "features", None)
        try:
            saved = self._read_feature_inventory()
            if (saved is not None and (saved["ledger"] != ledger
                    or saved["baseline_frame"] != getattr(self, "_baseline_frame", None))):
                raise ValueError("Restore the recorded feature inventory before checking")
        except (OSError, ValueError) as exc:
            return {"status": "unknown", "reason": str(exc)}
        if ledger is None:
            return {"status": "unknown", "reason": "Record a drawing-derived feature ledger first."}
        scoped_ledger = ledger
        if feature_id is not None:
            selected = [feature for feature in ledger["features"] if feature["id"] == feature_id]
            if not selected:
                return {"error": "No recorded feature has this id.", "feature_id": feature_id}
            scoped_ledger = {**ledger, "features": selected}
        output_hash = None
        if banked:
            try:
                shape, output_hash = self._read_banked_shape()
            except MemoryError:
                raise
            except Exception as exc:
                self._banked_feature_checks = None
                return {"status": "unknown", "reason": f"Cannot check the banked STEP: {type(exc).__name__}: {exc}"}
        else:
            session = self.bd._resolve_session()._session
            if object_name:
                if object_name not in session.objects:
                    return {"status": "unknown", "reason": f"Unknown registered object: {object_name}"}
                shape = session.objects[object_name]
            else:
                shape = session.current_shape
        evaluator = evaluate_inventory if banked else evaluate
        report = evaluator(shape, scoped_ledger, baseline=getattr(self, "_original_baseline", None),
                          baseline_frame=getattr(self, "_baseline_frame", None),
                          probe_budget=probe_budget)
        report["schema_version"] = 1
        report["geometry_revision"] = getattr(self, "_build_n", 0)
        report["session_epoch"] = self._requirement_epoch
        report["verification_context"] = self._witness_context("feature")
        report["ledger_sha256"] = self._feature_ledger_hash()
        report["object_name"] = "<banked STEP>" if banked else object_name or "<current shape>"
        if banked:
            report["output_sha256"] = output_hash
        report["scope"] = {"recorded_features": len(ledger["features"]),
                           "checked_features": [feature["id"] for feature in scoped_ledger["features"]],
                           "protected_points_included": True,
                           "all_features": feature_id is None}
        evidence_dir = self.work / "feature-checks"
        if evidence_dir.is_symlink():
            raise ValueError("Feature evidence directory must not be a symlink")
        evidence_dir.mkdir(exist_ok=True)
        evidence_path = evidence_dir / f"{time.time_ns()}.json"
        encoded = json.dumps(report, indent=2)
        with evidence_path.open("x", encoding="utf-8") as fh:
            fh.write(encoded)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.work,
                                         prefix="feature-checks-", suffix=".tmp", delete=False) as fh:
            latest = Path(fh.name)
            fh.write(encoded)
        try:
            os.replace(latest, self.work / ("feature-checks.json" if banked else "feature-live-checks.json"))
        finally:
            latest.unlink(missing_ok=True)
        response = dict(report)
        response["evidence_file"] = str(evidence_path)
        issues, issue_count = [], 0

        def include_issue(issue):
            nonlocal issue_count
            issue_count += 1
            if len(issues) < 24:
                issues.append(issue)
            elif issue["status"] == "contradicted":
                for index in range(len(issues) - 1, -1, -1):
                    if issues[index]["status"] != "contradicted":
                        del issues[index]
                        issues.append(issue)
                        break

        for feature in report["features"]:
            for member in feature["members"]:
                for check in member["checks"]:
                    if check["status"] != "sampled_consistent":
                        include_issue({"feature": feature["id"], "member": member["id"], **check})
        for point in report["protected_points"]:
            for check in point["checks"]:
                if check["status"] != "sampled_consistent":
                    include_issue({"protected_point": point["id"], **check})
        issues.sort(key=lambda issue: issue["status"] != "contradicted")
        response["point_issues"] = issues
        response["point_issues_total"] = issue_count
        response["point_issues_omitted"] = issue_count - len(issues)
        response["repair_details"] = "Contradictions precede unknown observations. Use verification_issues() for current saved-bank source expectations, member details and paginated examples; omitted observations are not successful checks. Live/partial checks cannot approve the saved STEP."
        if feature_id is not None:
            response["requested_feature"] = feature_id
        self._feature_checks = report
        if banked:
            self._banked_feature_checks = report
        return response
