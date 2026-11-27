"""V11 verification: extracted native behavior with explicit responsibilities."""
from cadai.v11.common import *


class VerificationMixin:
    def _invalidate_verification_snapshot(self):
        cache = getattr(self, "_verification_snapshot_cache", None)
        if cache is not None:
            cache.invalidate()


    def _verification_snapshot(self):
        from cadai.v11.evidence_snapshot import SnapshotCache
        # Hydrate the source identity before deriving the content key. These
        # independent validators still reject an externally changed inventory.
        try:
            inventory = self._requirement_inventory()
        except (OSError, ValueError, TypeError, AttributeError):
            self._invalidate_verification_snapshot()
            raise
        cache = getattr(self, "_verification_snapshot_cache", None)
        if cache is None:
            self._verification_snapshot_cache = cache = SnapshotCache()
        return cache.current(self, lambda key: self._derive_verification_snapshot(key, inventory))


    def _derive_verification_snapshot(self, key, inventory):
        from cadai.v11.requirement_checks import status_for_checks
        from cadai.v11.evidence_snapshot import reconciled_coverage
        revision = getattr(self, "_build_n", 0)
        reports = self._requirement_check_reports()
        checks = {identity: status_for_checks(entry.get("checks", []), **reports)
                  for identity, entry in inventory.items()}
        entries = []
        for identity, source in inventory.items():
            entry = dict(source)
            if entry["status"] == "checked" and (
                    entry.get("geometry_revision") != revision
                    or entry.get("session_epoch") != self._requirement_epoch):
                entry["status"] = "stale"
            elif entry["status"] == "checked":
                entry["verification"] = checks[identity]
                if entry["verification"]["status"] != "consistent":
                    entry["status"] = "unverified"
            entries.append(entry)
        # This private eligibility view evaluates quantities once. It cannot
        # publish checked owners; strict completion below uses actual entries.
        eligible = [dict(entry, status="checked", verification=checks[identity])
                    for identity, entry in inventory.items()]
        numerical = self._dimension_completion(eligible, reports)
        dimensions = (self._dimension_completion(entries, reports) if numerical.get("issue")
                      else reconciled_coverage(self.dims, entries, numerical))
        unresolved = [entry["id"] for entry in entries if entry["status"] != "checked"]
        unresolved.extend("dimension:" + identity for identity in dimensions["unresolved"])
        completion = self._completion_report(entries, dimensions, unresolved, revision)
        inventory_checks = []
        for ledger, name, kind in ((getattr(self, "features", None), "features", "feature"),
                                  (getattr(self, "features", None), "protected_points", "protected_point"),
                                  (getattr(self, "sections", None), "sections", "section")):
            if isinstance(ledger, dict):
                inventory_checks.extend({"kind": kind, "id": row["id"]}
                                        for row in ledger.get(name, []))
        if getattr(self, "mode", None) == "edit":
            inventory_checks.append({"kind": "material_preservation"})
        checkpoint = bool(getattr(self, "_banked_sha256", None)
                          or (self.work / "bank-receipt.json").exists())
        current = (getattr(self, "_banked_sha256", None) is not None
                   and getattr(self, "_banked_revision", None) == revision
                   and key.output_sha256 == self._banked_sha256)
        return {"schema_version": 1, "key_sha256": key.digest,
                "dependencies": key.dependencies, "output_sha256": key.output_sha256,
                "geometry_revision": revision, "checkpoint": checkpoint, "bank_current": current,
                "requirements": inventory, "dimensions": self.dims, "reports": reports,
                "checks_by_requirement": checks, "numerical": numerical, "completion": completion,
                "needs_recovery": getattr(self, "_needs_recovery", False),
                "inventory_checks": inventory_checks,
                "unread_sheets": [sheet for sheet in range(1, len(self.drawings) + 1)
                                  if sheet not in getattr(self, "_read_sheets", set())],
                "source_ambiguities": [identity for identity, entry in inventory.items()
                                       if entry.get("status") == "blocked" and entry.get("evidence", "").strip()]}


    @staticmethod
    def _completion_report(entries, dimensions, unresolved, revision):
        return {"status": "inventory_missing" if not entries else
                ("unresolved" if unresolved or dimensions["status"] != "consistent" else "reported_checked"),
                "geometry_revision": revision, "unresolved": unresolved, "entries": entries,
                "dimension_coverage": dimensions,
                "next_actions": (["record_requirements: publish source-derived obligations before declaring any checked"] if not entries else [])
                    + (["record_features / record_sections: bind unresolved source readings to located numerical quantities; a current bank is checked automatically",
                        "analyze: calculate source-derived bindings or inspect the candidate without a geometry mutation",
                        "reconcile_requirements: submit explicit requirement IDs only after their current saved checks are consistent",
                        "completion_status: inspect remaining unknowns or contradictions; repair only the identified failure"] if unresolved else []),
                "note": "Checked declarations require linked current saved-output evidence. Source interpretation and complete drawing coverage remain caller assertions; finite witnesses and recorded sections do not prove full geometric fidelity."}


    def _write_verification_bar(self):
        from cadai.v11.completion_evidence import capture
        snapshot = None
        evidence, evidence_issue = None, None
        try:
            snapshot = self._verification_snapshot()
            evidence = snapshot["dependencies"]
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            evidence_issue = str(exc)
        completion = snapshot["completion"] if snapshot is not None else self._uncached_completion_status()
        reasons = []
        if evidence_issue:
            reasons.append("Completion dependencies are unreadable: " + evidence_issue)
        revision = getattr(self, "_build_n", 0)
        if getattr(self, "_banked_revision", None) != revision:
            reasons.append("Bank the current candidate through the written STEP gate.")
        if completion["status"] != "reported_checked":
            if completion.get("issue"):
                reasons.append("Restore the recorded requirement inventory for unchanged declared inputs: " + completion["issue"])
            else:
                reasons.append("Reconcile the requirement inventory: " +
                               (", ".join(completion["unresolved"]) or "inventory missing"))
        dimensions = completion.get("dimension_coverage", {})
        if dimensions.get("status") != "consistent":
            reasons.append("Reconcile known dimension readings: " +
                           (dimensions.get("issue") or ", ".join(dimensions.get("unresolved", []))
                            or "dimension ownership is unknown"))
        unread = [i for i in range(1, len(self.drawings) + 1) if i not in self._read_sheets]
        if unread:
            reasons.append(f"Read declared sheets {unread}.")
        checks = getattr(self, "_banked_feature_checks", None)
        features = getattr(self, "features", None)
        feature_path, feature_history = self.work / "features.json", self.work / "feature-history"
        feature_state = self.work / "features-state.json"
        feature_inventory_ok = False
        if features is not None or any(path.exists() or path.is_symlink()
                                       for path in (feature_path, feature_history, feature_state)):
            try:
                saved = self._read_feature_inventory()
                if (saved is None or saved["ledger"] != features
                        or saved["baseline_frame"] != getattr(self, "_baseline_frame", None)):
                    raise ValueError("Feature readings differ from this session")
                feature_inventory_ok = True
            except (OSError, ValueError):
                reasons.append("Restore the recorded feature inventory for unchanged declared inputs.")
        if feature_inventory_ok and (features["features"] or features["protected_points"]):
            from cadai.v11.feature_witness import report_covers_inventory
            scope = checks.get("scope") if isinstance(checks, dict) else None
            if (not isinstance(checks, dict) or type(checks.get("schema_version")) is not int
                    or checks.get("schema_version") != 1
                    or checks.get("geometry_revision") != revision
                    or not self._witness_epoch_current(checks, "feature")
                    or checks.get("output_sha256") != getattr(self, "_banked_sha256", None)
                    or checks.get("ledger_sha256") != self._feature_ledger_hash()
                    or not self._saved_check_matches(self.work / "feature-checks.json", checks)
                    or not isinstance(scope, dict) or scope.get("all_features") is not True):
                reasons.append("Run verify_banked_features for fresh full checks on the saved candidate.")
            elif not report_covers_inventory(self.features, checks):
                reasons.append("Saved feature report does not cover every recorded member and protected point; run verify_banked_features.")
            elif (checks.get("status") != "sampled_consistent"
                    or any(feature.get("status") != "sampled_consistent"
                           or any(member.get("status") != "sampled_consistent"
                                  for member in feature["members"])
                           for feature in checks["features"])
                    or any(point.get("status") != "sampled_consistent"
                           for point in checks["protected_points"])):
                reasons.append("Resolve contradicted or unknown feature witnesses.")
        sections = getattr(self, "sections", None)
        section_paths = [self.work / name for name in ("sections.json", "sections-state.json", "section-history")]
        section_inventory_ok = False
        if sections is not None or any(path.exists() or path.is_symlink() for path in section_paths):
            try:
                from cadai.v11.section_witness import report_covers_inventory
                saved = self._read_section_inventory()
                if saved is None or saved["ledger"] != sections:
                    raise ValueError("Section readings differ from this session or declared inputs")
                section_inventory_ok = True
            except (OSError, ValueError):
                reasons.append("Restore the recorded section inventory for unchanged declared inputs.")
            if section_inventory_ok and sections["sections"]:
                section_checks = getattr(self, "_banked_section_checks", None)
                scope = section_checks.get("scope") if isinstance(section_checks, dict) else None
                if (not isinstance(section_checks, dict) or section_checks.get("schema_version") != 1
                        or section_checks.get("geometry_revision") != revision
                        or not self._witness_epoch_current(section_checks, "section")
                        or section_checks.get("output_sha256") != getattr(self, "_banked_sha256", None)
                        or section_checks.get("ledger_sha256") != self._section_ledger_hash()
                        or not self._saved_check_matches(self.work / "section-checks.json", section_checks)
                        or not isinstance(scope, dict) or scope.get("all_sections") is not True):
                    reasons.append("Run verify_banked_sections for fresh full checks on the saved candidate.")
                elif not report_covers_inventory(sections, section_checks):
                    reasons.append("Saved section report does not cover every recorded primitive and tangency; run verify_banked_sections.")
                elif (section_checks.get("status") != "consistent"
                        or any(section.get("status") != "consistent"
                               or section.get("section_status") != "resolved"
                               or any(item.get("status") != "consistent"
                                      for item in section["primitives"] + section["tangencies"])
                               for section in section_checks["sections"])):
                    reasons.append("Resolve contradicted or unknown located section details.")
        edit_path, policy_path = self.work / "edit-checks.json", self.work / "edit-policy.json"
        if getattr(self, "mode", None) == "edit":
            edit_evidence_recorded = any(path.exists() or path.is_symlink()
                                         for path in (edit_path, policy_path))
            try:
                from cadai.v11.edit_preservation import normalize_policy, policy_hash
                if edit_path.is_symlink() or policy_path.is_symlink():
                    raise ValueError("Edit check and policy must not be symlinks")
                policy = json.loads(policy_path.read_text(encoding="utf-8"))
                if not isinstance(policy, dict) or policy.get("schema_version") != 1:
                    raise ValueError("Invalid saved edit policy")
                policy = normalize_policy(policy.get("frame"), policy.get("regions"),
                                          policy.get("volume_tolerance_mm3"))
                edit_check = json.loads(edit_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                edit_check = None
            if (not isinstance(edit_check, dict) or edit_check != getattr(self, "_banked_edit_checks", None)
                    or edit_check.get("geometry_revision") != revision
                    or edit_check.get("output_sha256") != getattr(self, "_banked_sha256", None)
                    or edit_check.get("policy_sha256") != policy_hash(policy)
                    or not self._witness_epoch_current(edit_check, "edit")):
                reasons.append("Run compare_edit_material again for fresh saved-output preservation evidence."
                               if edit_evidence_recorded else
                               "Run compare_edit_material on the saved candidate with source-derived intended edit regions; "
                               "surrounding material preservation has not been checked.")
            elif edit_check.get("status") != "consistent":
                reasons.append("Resolve contradicted or unknown material changes outside the intended edit regions.")
        output = Path(self.out) if self.out else None
        if output is None or not output.is_file() or output.is_symlink():
            reasons.append("No banked output STEP is available.")
        actual_hash = hashlib.sha256(output.read_bytes()).hexdigest() \
            if output and output.is_file() and not output.is_symlink() else None
        if not getattr(self, "_banked_sha256", None) or actual_hash != self._banked_sha256:
            reasons.append("The saved STEP does not match this session's banking receipt.")
        diagnostics = self._repair_diagnostic_page(completion,
            snapshot["reports"] if snapshot is not None else self._requirement_check_reports(), {})
        context_current = evidence is not None
        if evidence is not None:
            try:
                if capture(self.work, self.drawings, getattr(self, "input_step", None)) != evidence:
                    reasons.append("Declared inputs or completion records changed during verification; recheck them.")
                    context_current = False
            except (OSError, ValueError) as exc:
                reasons.append("Completion dependencies became unreadable: " + str(exc))
                context_current = False
        try:
            if self._diagnostic_output_hash() != actual_hash:
                reasons.append("The saved STEP changed during verification; recheck the banked candidate.")
                context_current = False
        except (OSError, ValueError) as exc:
            reasons.append("The saved STEP became unreadable: " + str(exc))
            context_current = False
        report = {"schema_version": 1, "passed": not reasons, "reasons": reasons,
                  "geometry_revision": revision, "requirements": completion,
                  "output_sha256": getattr(self, "_banked_sha256", None),
                  "completion_evidence": evidence,
                  "limits": "Requirement coverage and interpretation remain caller-reported. Checked entries require linked harness-owned evidence on this saved STEP. Bore witnesses are finite samples; analytic section checks cover only the recorded planes and details. This bar is not a benchmark score or full conformance proof."}
        if context_current:
            report["repair_diagnostics"] = diagnostics
        self._save_verification_bar(report)
        return report


    @staticmethod
    def _saved_check_matches(path, report):
        if path.is_symlink() or not path.is_file():
            return False
        try:
            return json.loads(path.read_text(encoding="utf-8")) == report
        except (OSError, ValueError):
            return False


    def _save_verification_bar(self, report):
        from cadai.v11.mcp_supervisor import atomic_json
        atomic_json(self.work / "verification-bar.json", report)


    def _dimension_completion(self, entries, reports=None):
        from cadai.v11.dimension_coverage import coverage, normalize_readings, verified_coverage
        from cadai.v11.infrastructure_failure import reason
        report = coverage(self.dims, entries)
        try:
            failure = reason(self.work)
            if failure:
                raise ValueError("Terminal infrastructure failure; dimension completion cannot be established: " + failure)
            saved = self._read_dimension_inventory()
            mirror = self.work / "dims.json"
            if saved is None:
                if self.dims or mirror.exists() or mirror.is_symlink():
                    raise ValueError("Publish the known dimension readings through record_dimensions before completion")
            else:
                rows = saved["ledger"]["dimensions"]
                if rows != normalize_readings(self.dims):
                    raise ValueError("Dimension readings differ from this session")
                if mirror.is_symlink() or not mirror.is_file() or normalize_readings(
                        json.loads(mirror.read_text(encoding="utf-8"))) != rows:
                    raise ValueError("The dimension transcription mirror is missing or changed; restore its recorded readings")
        except (OSError, ValueError) as exc:
            report["status"], report["issue"] = "unknown", str(exc)
            for row in report["readings"]:
                row.update(status="unknown", reason=str(exc))
            report["unresolved"] = [row["id"] for row in report["readings"]]
            report["counts"].update(consistent=0, unknown=len(report["readings"]))
            return report
        reports = reports or {}
        return verified_coverage(self.dims, entries,
            feature_ledger=getattr(self, "features", None), section_ledger=getattr(self, "sections", None),
            feature_report=reports.get("feature_report"), section_report=reports.get("section_report"))


    def _completion_status(self):
        try:
            return self._verification_snapshot()["completion"]
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            completion = self._uncached_completion_status()
            if completion["status"] not in ("inventory_missing", "inventory_unresolved"):
                completion.update(status="inventory_unresolved", issue=str(exc))
                completion["unresolved"] = [entry["id"] for entry in completion["entries"]]
            return completion


    def _uncached_completion_status(self):
        revision = getattr(self, "_build_n", 0)
        try:
            inventory = self._requirement_inventory()
        except (OSError, ValueError) as exc:
            known = getattr(self, "_requirements", {})
            if isinstance(exc, PendingRequirementPublication):
                known = exc.state["entries"]
            return {"status": "inventory_unresolved", "geometry_revision": revision,
                    "unresolved": list(known) if isinstance(known, dict) else [],
                    "entries": [], "issue": str(exc), "dimension_coverage": self._dimension_completion([]),
                    "note": "Preserve the checkpoint and restore the recorded requirements for unchanged declared inputs. Missing or changed readings cannot clear a known obligation."}
        from cadai.v11.requirement_checks import status_for_checks
        reports = self._requirement_check_reports() if any(
            entry["status"] == "checked" and entry.get("checks") for entry in inventory.values()) else {}
        entries = []
        for entry in inventory.values():
            entry = dict(entry)
            if entry["status"] == "checked" and (
                    entry.get("geometry_revision") != revision
                    or entry.get("session_epoch") != self._requirement_epoch):
                entry["status"] = "stale"
            elif entry["status"] == "checked":
                entry["verification"] = status_for_checks(entry.get("checks", []), **reports)
                if entry["verification"]["status"] != "consistent":
                    entry["status"] = "unverified"
            entries.append(entry)
        unresolved = [entry["id"] for entry in entries if entry["status"] != "checked"]
        dimensions = self._dimension_completion(entries, reports)
        unresolved.extend("dimension:" + identity for identity in dimensions["unresolved"])
        return {"status": "inventory_missing" if not entries else
                ("unresolved" if unresolved or dimensions["status"] != "consistent" else "reported_checked"),
                "geometry_revision": revision, "unresolved": unresolved, "entries": entries,
                "dimension_coverage": dimensions,
                "next_actions": (["record_requirements: publish source-derived obligations before declaring any checked"] if not entries else [])
                    + (["record_features / record_sections: bind unresolved source readings to located numerical quantities; a current bank is checked automatically",
                        "analyze: calculate source-derived bindings or inspect the candidate without a geometry mutation",
                        "reconcile_requirements: submit explicit requirement IDs only after their current saved checks are consistent",
                        "completion_status: inspect remaining unknowns or contradictions; repair only the identified failure"] if unresolved else []),
                "note": "Checked declarations require linked current saved-output evidence. Source interpretation and complete drawing coverage remain caller assertions; finite witnesses and recorded sections do not prove full geometric fidelity."}


    def _requirement_check_reports(self):
        reports = {}
        revision = getattr(self, "_build_n", 0)
        digest = getattr(self, "_banked_sha256", None)
        output = Path(self.out) if self.out else None
        receipt_path = self.work / "bank-receipt.json"
        try:
            if (not digest or getattr(self, "_banked_revision", None) != revision
                    or output is None or output.is_symlink() or not output.is_file()
                    or receipt_path.is_symlink() or not receipt_path.is_file()):
                return reports
            receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
            if (not isinstance(receipt, dict) or receipt.get("output_path") != str(output.resolve())
                    or receipt.get("sha256") != digest
                    or hashlib.sha256(output.read_bytes()).hexdigest() != digest):
                return reports
        except (OSError, ValueError):
            return reports

        def current(report, path, kind):
            return (isinstance(report, dict) and type(report.get("schema_version")) is int
                    and report["schema_version"] == 1
                    and type(report.get("geometry_revision")) is int
                    and report["geometry_revision"] == revision
                    and type(report.get("session_epoch")) is int
                    and self._witness_epoch_current(report, kind)
                    and report.get("output_sha256") == digest
                    and self._saved_check_matches(path, report))

        try:
            from cadai.v11.feature_witness import report_covers_inventory
            ledger = getattr(self, "features", None)
            saved = self._read_feature_inventory()
            report = getattr(self, "_banked_feature_checks", None)
            if (saved is not None and saved["ledger"] == ledger
                    and saved["baseline_frame"] == getattr(self, "_baseline_frame", None)
                    and current(report, self.work / "feature-checks.json", "feature")
                    and report.get("ledger_sha256") == self._feature_ledger_hash()
                    and isinstance(report.get("scope"), dict) and report["scope"].get("all_features") is True
                    and report_covers_inventory(ledger, report)):
                reports["feature_report"] = report
        except (OSError, ValueError, TypeError):
            pass
        try:
            from cadai.v11.section_witness import report_covers_inventory
            ledger = getattr(self, "sections", None)
            saved = self._read_section_inventory()
            report = getattr(self, "_banked_section_checks", None)
            if (saved is not None and saved["ledger"] == ledger
                    and current(report, self.work / "section-checks.json", "section")
                    and report.get("ledger_sha256") == self._section_ledger_hash()
                    and isinstance(report.get("scope"), dict) and report["scope"].get("all_sections") is True
                    and report_covers_inventory(ledger, report)):
                reports["section_report"] = report
        except (OSError, ValueError, TypeError):
            pass
        try:
            from cadai.v11.edit_preservation import normalize_policy, policy_hash
            path = self.work / "edit-policy.json"
            report = getattr(self, "_banked_edit_checks", None)
            if self.mode == "edit" and not path.is_symlink() and current(report, self.work / "edit-checks.json", "edit"):
                saved = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(saved, dict) or type(saved.get("schema_version")) is not int or saved["schema_version"] != 1:
                    raise ValueError("Invalid saved edit policy")
                policy = normalize_policy(saved.get("frame"), saved.get("regions"), saved.get("volume_tolerance_mm3"))
                if report.get("policy_sha256") == policy_hash(policy):
                    reports["material_report"] = report
        except (OSError, ValueError, TypeError):
            pass
        return reports


    def _repair_diagnostic_page(self, completion, reports, args):
        from cadai.v11.repair_diagnostics import diagnostic_page
        readings = {}
        for kind in ("feature", "section"):
            ledger = getattr(self, "features" if kind == "feature" else "sections", None)
            try:
                saved = self._read_feature_inventory() if kind == "feature" else self._read_section_inventory()
                if (saved is not None and saved["ledger"] == ledger
                        and (kind != "feature" or saved["baseline_frame"] == getattr(self, "_baseline_frame", None))):
                    readings[kind + "_ledger"] = ledger
            except (OSError, ValueError, TypeError):
                pass
        return diagnostic_page(completion, **reports,
            **readings,
            offset=args.get("offset", 0), limit=args.get("limit", 8),
            requirement_id=args.get("requirement_id"),
            observations_offset=args.get("observations_offset", 0),
            observations_limit=args.get("observations_limit", 4))


    def _diagnostic_output_hash(self):
        output = Path(self.out) if self.out else None
        if output is None or not output.exists() and not output.is_symlink():
            return None
        if output.is_symlink() or not output.is_file():
            raise ValueError("Diagnostic output must be a regular STEP file")
        return hashlib.sha256(output.read_bytes()).hexdigest()


    def _verification_issues(self, args):
        from cadai.v11.completion_evidence import capture
        try:
            snapshot = self._verification_snapshot()
            evidence, digest = snapshot["dependencies"], snapshot["output_sha256"]
            completion, reports = snapshot["completion"], snapshot["reports"]
            page = self._repair_diagnostic_page(completion, reports, args)
            if (capture(self.work, self.drawings, getattr(self, "input_step", None)) != evidence
                    or self._diagnostic_output_hash() != digest):
                raise ValueError("Diagnostic inputs, records or saved STEP changed during inspection")
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            return {"error": str(exc), "diagnostics_context_current": False,
                    "issues": [], "note": "Reconcile the recorded inputs and readings, then recheck the current banked geometry. Stale repair examples are withheld."}
        return dict(page, diagnostics_context_current=True,
                    geometry_revision=getattr(self, "_build_n", 0),
                    session_epoch=self._requirement_epoch, output_sha256=digest,
                    current_saved_reports=sorted(reports))


    def _reconcile_requirements(self, ids):
        from cadai.v11.evidence_snapshot import reconciled_coverage
        if (not isinstance(ids, list) or not ids or len(ids) > 2048
                or any(not isinstance(identity, str) or not identity.strip() for identity in ids)
                or len(set(ids)) != len(ids)):
            return {"error": "Supply distinct existing requirement ids."}
        try:
            snapshot = self._verification_snapshot()
            inventory = snapshot["requirements"]
            if any(identity not in inventory for identity in ids):
                raise ValueError("Unknown requirement id; record its source interpretation first")
            blocked = [identity for identity in ids if inventory[identity].get("status") == "blocked"]
            if blocked:
                raise ValueError("Blocked source readings need an explicit sourced resolution before reconciliation: "
                                 + ", ".join(blocked))
            reports = snapshot["reports"]
            entries = {entry["id"]: entry for entry in snapshot["completion"]["entries"]}
            selected = []
            for identity in ids:
                entry = dict(inventory[identity])
                check = snapshot["checks_by_requirement"][identity]
                if check["status"] != "consistent":
                    raise ValueError(identity + ": current saved native checks are " + check["status"])
                entry.update(status="checked", geometry_revision=getattr(self, "_build_n", 0),
                             session_epoch=self._requirement_epoch, verification=check,
                             evidence="Explicit source reconciliation against current saved native checks.")
                entries[identity] = entry
                selected.append(entry)
            dimensions = (self._dimension_completion(list(entries.values()), reports)
                if snapshot["numerical"].get("issue") else
                reconciled_coverage(self.dims, list(entries.values()), snapshot["numerical"]))
            owned = {reading for entry in selected for reading in entry.get("dimension_ids", [])}
            readings = {reading["id"]: reading for reading in dimensions["readings"]}
            if any(reading not in readings or readings[reading]["status"] != "consistent" for reading in owned):
                raise ValueError("Owned numerical readings remain missing, unknown or contradicted; repair them before reconciliation")
            return self._record_requirements(selected)
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            return {"error": str(exc), "updated": [], "note": "Expectations and statuses preserved; use verification_issues for current failures."}


    def _witness_context(self, kind, reading_epoch=None):
        from cadai.v11.session_state import input_fingerprints
        epoch = getattr(self, "_verification_session_epoch", None)
        if type(epoch) is not int:
            return None
        context = {"session_epoch": epoch,
                   "reading_epoch": self._requirement_epoch if reading_epoch is None else reading_epoch,
                   "inputs": input_fingerprints(self.drawings, getattr(self, "input_step", None))}
        if kind == "feature":
            context.update(ledger_sha256=self._feature_ledger_hash(),
                           baseline_frame=getattr(self, "_baseline_frame", None))
        elif kind == "section":
            context["ledger_sha256"] = self._section_ledger_hash()
        elif kind == "edit":
            from cadai.v11.edit_preservation import normalize_policy, policy_hash
            path = self.work / "edit-policy.json"
            if path.is_symlink():
                raise ValueError("Edit policy must not be a symlink")
            policy = json.loads(path.read_text(encoding="utf-8"))
            policy = normalize_policy(policy.get("frame"), policy.get("regions"),
                                      policy.get("volume_tolerance_mm3"))
            context["policy_sha256"] = policy_hash(policy)
        else:
            raise ValueError("Unknown witness kind")
        return context


    def _witness_epoch_current(self, report, kind):
        # Reading updates stale declarations, not unchanged native measurements.
        if type(report.get("session_epoch")) is not int:
            return False
        if report.get("verification_context") is None:
            return report["session_epoch"] == self._requirement_epoch
        try:
            context = self._witness_context(kind, report["session_epoch"])
            return context is not None and report["verification_context"] == context
        except (OSError, ValueError, TypeError, AttributeError):
            return False


    def _check_recorded_bank(self, kind):
        # Source publication can follow banking. Measure the saved artifact
        # immediately instead of sending the caller through live diagnostics.
        if (not getattr(self, "_banked_sha256", None)
                or getattr(self, "_banked_revision", None) != getattr(self, "_build_n", 0)):
            return {"status": "pending_bank", "reason": "Bank the current candidate to check these readings on the saved STEP."}
        try:
            if self._diagnostic_output_hash() != self._banked_sha256:
                return {"status": "unknown", "reason": "The saved STEP differs from this session's banking receipt."}
            return (self._verify_sections(banked=True) if kind == "section"
                    else self._verify_features(banked=True))
        except MemoryError:
            raise
        except Exception as exc:
            setattr(self, "_banked_" + kind + "_checks", None)
            return {"status": "unknown", "reason": f"Saved STEP verification failed: {type(exc).__name__}: {exc}"}
