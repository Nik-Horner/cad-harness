"""V11 source inventory: extracted native behavior with explicit responsibilities."""
from cadai.v11.common import *


class SourceInventoryMixin:
    def _validate_requirement_entries(self, inventory):
        from cadai.v11.requirement_checks import normalize_checks
        from cadai.v11.dimension_coverage import normalize_dimension_ids
        if not isinstance(inventory, dict) or not inventory:
            raise ValueError("Recorded requirements must be a nonempty entry map")
        for identity, entry in inventory.items():
            if (not isinstance(identity, str) or not identity.strip() or identity != identity.strip()
                    or not isinstance(entry, dict) or entry.get("id") != identity
                    or not isinstance(entry.get("requirement"), str) or not entry["requirement"].strip()):
                raise ValueError("Invalid recorded requirement identity or meaning")
            readings = [entry]
            history = entry.get("history")
            if not isinstance(history, list):
                raise ValueError("Invalid recorded requirement history")
            for previous in history:
                if (not isinstance(previous, dict) or not isinstance(previous.get("correction"), str)
                        or not previous["correction"].strip()
                        or not isinstance(previous.get("requirement"), str) or not previous["requirement"].strip()):
                    raise ValueError("Invalid recorded requirement correction")
                readings.append(previous)
            for reading in readings:
                if "checks" in reading and normalize_checks(reading["checks"]) != reading["checks"]:
                    raise ValueError("Invalid or noncanonical recorded requirement check bindings")
                if "dimension_ids" in reading and normalize_dimension_ids(reading["dimension_ids"]) != reading["dimension_ids"]:
                    raise ValueError("Invalid or noncanonical recorded dimension ownership")
                source = reading.get("source")
                if (not isinstance(source, dict) or not isinstance(source.get("view"), str)
                        or not source["view"].strip()):
                    raise ValueError("Recorded requirements need a source sheet and view")
                sheet = source.get("sheet")
                if not (sheet == "edit_instruction" and self.mode == "edit"
                        or type(sheet) is int and 1 <= sheet <= len(self.drawings)):
                    raise ValueError("Requirement source must be a declared sheet or this edit instruction")
                if sheet == "edit_instruction" and not re.fullmatch(
                        r"[0-9a-f]{64}", os.environ.get("HARNESS_INSTRUCTION_SHA256", "")):
                    raise ValueError("Edit-instruction requirements need the driver's instruction identity")
                status, evidence = reading.get("status"), reading.get("evidence")
                if (status not in ("pending", "built", "checked", "blocked")
                        or not isinstance(evidence, str)
                        or status in ("checked", "blocked") and not evidence.strip()):
                    raise ValueError("Invalid recorded requirement status or evidence")
            if any(type(entry.get(key)) is not int or entry[key] < 0
                   for key in ("geometry_revision", "session_epoch")):
                raise ValueError("Invalid recorded requirement revision or session")
        return inventory


    def _read_requirement_state(self):
        from cadai.v11.session_state import input_fingerprints
        from cadai.v11.infrastructure_failure import reason
        failure = getattr(self, "_requirement_publication_failed", None) or reason(self.work)
        if failure:
            raise ValueError("Terminal infrastructure failure; requirement completion cannot be established: " + failure)
        path = self.work / "requirements-state.json"
        if path.is_symlink():
            raise ValueError("Requirement publication state must not be a symlink")
        if not path.exists():
            return None
        state = json.loads(path.read_text(encoding="utf-8"))
        if (not isinstance(state, dict) or type(state.get("schema_version")) is not int
                or state.get("schema_version") != 1 or type(state.get("committed")) is not bool):
            raise ValueError("Invalid or unbound requirement publication state")
        inputs = input_fingerprints(self.drawings, getattr(self, "input_step", None))
        if state.get("inputs") != inputs or (getattr(self, "_progress_inputs", None) is not None
                                            and self._progress_inputs != inputs):
            raise ValueError("Declared inputs changed; cannot reuse prior requirement readings")
        return {"schema_version": 1, "inputs": inputs,
                "entries": self._validate_requirement_entries(state.get("entries")),
                "committed": state["committed"]}


    def _read_requirement_inventory(self):
        from cadai.v11.session_state import input_fingerprints
        path = self.work / "requirements.json"
        state_path = self.work / "requirements-state.json"
        if path.is_symlink():
            raise ValueError("Requirement inventory must not be a symlink")
        state = self._read_requirement_state()
        if state is not None and not state["committed"]:
            raise PendingRequirementPublication(state)
        if not path.exists():
            history = self.work / "requirements-history"
            if (getattr(self, "_requirements", None) or history.exists() or history.is_symlink()
                    or state_path.exists() or state_path.is_symlink()):
                raise ValueError("Recorded requirement inventory is missing")
            return None
        saved = json.loads(path.read_text(encoding="utf-8"))
        if (not isinstance(saved, dict) or type(saved.get("schema_version")) is not int
                or saved.get("schema_version") != 1):
            raise ValueError("Invalid or unbound saved requirement inventory")
        inputs = input_fingerprints(self.drawings, getattr(self, "input_step", None))
        if saved.get("inputs") != inputs or (getattr(self, "_progress_inputs", None) is not None
                                            and self._progress_inputs != inputs):
            raise ValueError("Declared inputs changed; cannot reuse prior requirement readings")
        inventory = self._validate_requirement_entries(saved.get("entries"))
        if state is None:
            raise ValueError("Recorded requirement publication state is missing")
        if state["entries"] != inventory or state["inputs"] != inputs:
            raise ValueError("Recorded requirement inventory differs from its publication state")
        return {"schema_version": 1, "inputs": inputs, "entries": inventory}


    def _requirement_inventory(self):
        saved = self._read_requirement_inventory()
        inventory = saved["entries"] if saved is not None else {}
        if hasattr(self, "_requirements") and self._requirements != inventory:
            raise ValueError("Recorded requirement readings differ from this session")
        self._requirements = inventory
        if saved is not None:
            self._progress_inputs = saved["inputs"]
        if not hasattr(self, "_requirement_epoch"):
            self._requirement_epoch = time.time_ns()
        return inventory


    def _read_dimension_inventory(self):
        from cadai.v11.dimension_inventory import read
        from cadai.v11.infrastructure_failure import reason
        from cadai.v11.session_state import input_fingerprints, recorded_dimensions
        failure = reason(self.work)
        if failure and failure.startswith("dimension_inventory:"):
            raise ValueError("Terminal infrastructure failure; dimension completion cannot be established: " + failure)
        paths = [self.work / name for name in ("dimensions.json", "dimensions-state.json", "dimension-history")]
        progress = self.work / "session-progress.json"
        owned = any(path.exists() or path.is_symlink() for path in paths)
        if (getattr(self, "_dimension_inputs", None) is None
                and not owned and not progress.exists() and not progress.is_symlink()):
            return None
        inputs = input_fingerprints(self.drawings, getattr(self, "input_step", None))
        if getattr(self, "_dimension_inputs", None) is not None and self._dimension_inputs != inputs:
            raise ValueError("Declared inputs changed; dimension readings cannot be reused")
        recorded = recorded_dimensions(self.work, inputs) or getattr(self, "_dimension_inputs", None) is not None
        if not owned and not recorded:
            return None
        return read(self.work, inputs, recorded=recorded)


    def _restore_dimension_inventory(self):
        from cadai.v11.reading_publication import PendingReadingPublication
        from cadai.v11.session_state import input_fingerprints, restore_progress
        try:
            try:
                saved = self._read_dimension_inventory()
            except PendingReadingPublication as exc:
                saved = exc.state
            if saved is not None:
                self.dims = saved["ledger"]["dimensions"]
                self._dimension_inputs = saved["inputs"]
            elif (self.work / "session-progress.json").exists() or (self.work / "session-progress.json").is_symlink():
                inputs = input_fingerprints(self.drawings, getattr(self, "input_step", None))
                dimensions, sheets = restore_progress(self.work, inputs)
                self.dims = dimensions
                self._read_sheets.update(sheets)
                self._progress_inputs = inputs
            return {"status": "restored" if self.dims else "not_recorded"}
        except (OSError, ValueError) as exc:
            return {"error": str(exc)}


    def _check_dimension_sources(self, rows, correction=None):
        sources = [row["source"] for row in rows if "source" in row]
        if correction is not None:
            sources.append(correction["source"])
        for source in sources:
            sheet = source["sheet"]
            if (sheet == "edit_instruction" and self.mode != "edit"
                    or type(sheet) is int and not 1 <= sheet <= len(self.drawings)):
                raise ValueError("Dimension source must cite a declared drawing sheet or edit instruction")
            if sheet == "edit_instruction" and not re.fullmatch(
                    r"[0-9a-f]{64}", os.environ.get("HARNESS_INSTRUCTION_SHA256", "")):
                raise ValueError("Edit-instruction dimension readings need the driver's instruction identity")


    def _record_dimensions(self, args):
        from cadai.v11.dimension_coverage import normalize_readings
        from cadai.v11.dimension_inventory import publish, reconcile
        from cadai.v11.feature_inventory import validate_correction
        from cadai.v11.mcp_supervisor import atomic_json
        from cadai.v11.reading_publication import PendingReadingPublication
        from cadai.v11.session_state import input_fingerprints, save_progress
        pending = None
        try:
            incoming = normalize_readings(self._reading_data(args, "dims", list))
            correction = validate_correction(args.get("correction"))
            self._check_dimension_sources(incoming, correction)
            try:
                saved = self._read_dimension_inventory()
            except PendingReadingPublication as exc:
                pending, saved = exc.state, exc.state
            previous = saved["ledger"]["dimensions"] if saved is not None else (normalize_readings(self.dims) or None)
            if saved is not None and previous != normalize_readings(self.dims):
                raise ValueError("Restore the recorded dimension readings before updating them")
            rows, changes = reconcile(previous, incoming, correction=correction, retire=args.get("retire", []))
            if saved is None:
                if changes["updated"] or changes["retired"]:
                    raise ValueError("Bind preloaded readings with record_dimensions(dims=[]) before correcting or retiring them")
                rows, changes = reconcile(None, rows)
                previous = None
            inputs = input_fingerprints(self.drawings, getattr(self, "input_step", None))
            if getattr(self, "_progress_inputs", None) is not None and self._progress_inputs != inputs:
                raise ValueError("Declared inputs changed; dimension readings cannot be reused")
            self._check_dimension_sources(rows, correction)
            mirror = self.work / "dims.json"
            if mirror.is_symlink():
                raise ValueError("Dimension transcription must not be a symlink")
            try:
                mirror_current = mirror.is_file() and json.loads(mirror.read_text(encoding="utf-8")) == rows
            except ValueError:
                mirror_current = False
        except (OSError, ValueError) as exc:
            return {"error": str(exc)}
        changed = changes["changed"] or pending is not None or not mirror_current
        if changed:
            self.dims, self._dimension_inputs = rows, inputs
            self._requirement_epoch = time.time_ns()
            try:
                save_progress(self.work, inputs, rows, self._read_sheets, dimension_inventory_recorded=True)
            except (OSError, ValueError) as exc:
                from cadai.v11 import infrastructure_failure
                detail = f"Cannot preserve attempted dimension progress: {type(exc).__name__}: {exc}"
                try:
                    infrastructure_failure.record(self.work, "dimension_inventory", detail,
                        details={"dimensions": {"schema_version": 1, "inputs": inputs, "ledger": {"dimensions": rows}}})
                except MemoryError:
                    raise
                except Exception as failure:
                    raise SystemExit(73) from failure
                return {"error": detail, "terminal_infrastructure_failure": True,
                        "note": "Preserve the checkpoint and attempted readings. Repair dimension storage before continuing this draw."}
        try:
            if changes["changed"] or pending is not None:
                history = None if not changes["changed"] else {
                    "inputs": inputs, "previous": None if previous is None else {"dimensions": previous},
                    "current": {"dimensions": rows}, "changes": changes, "correction": correction}
                result = publish(self.work, inputs, rows, history, pending=pending)
                if result.get("error"):
                    return result
            else:
                result = {}
            atomic_json(mirror, rows)
            if changed:
                self._save_verification_bar({"passed": False,
                    "reasons": ["Recorded readings changed; recheck the requirement inventory against the current candidate."]})
        except (OSError, ValueError) as exc:
            return {"error": str(exc), "note": "Keep the pending readings; retry publication for unchanged declared inputs."}
        self.dims, self._dimension_inputs = rows, inputs
        self._progress_inputs = inputs
        completion = self._completion_status()
        return {"recorded": len(rows), "changes": changes, **result,
                "dimension_coverage": completion["dimension_coverage"],
                "note": "Use the returned stable ids in record_requirements dimension_ids and bind each geometric reading to a typed measurement. Its recorded value must agree with the source expectation and current saved-STEP measurement."}


    def _record_requirements(self, entries):
        from cadai.v11.session_state import input_fingerprints
        from cadai.v11.mcp_supervisor import atomic_json
        from cadai.v11.requirement_checks import normalize_checks
        from cadai.v11.dimension_coverage import normalize_dimension_ids
        if not isinstance(entries, list) or not entries:
            return {"error": "Supply a nonempty requirement entry list."}
        retry_publication = False
        try:
            previous_inventory = self._requirement_inventory()
        except PendingRequirementPublication as exc:
            previous_inventory = exc.state["entries"]
            self._progress_inputs = exc.state["inputs"]
            retry_publication = True
            if not hasattr(self, "_requirement_epoch"):
                self._requirement_epoch = time.time_ns()
        except (OSError, ValueError) as exc:
            return {"error": str(exc)}
        inventory = dict(previous_inventory)
        seen = set()
        for entry in entries:
            if not isinstance(entry, dict):
                return {"error": "Each requirement must be an object."}
            for field in ("id", "requirement"):
                if not isinstance(entry.get(field), str) or not entry[field].strip():
                    return {"error": f"Requirement {field} must be a nonempty string."}
            if entry["id"] != entry["id"].strip():
                return {"error": "Requirement id must not have surrounding whitespace."}
            if entry["id"] in seen:
                return {"error": "Do not repeat an id in one update."}
            seen.add(entry["id"])
            source = entry.get("source")
            if not isinstance(source, dict) or not isinstance(source.get("view"), str) or not source["view"].strip():
                return {"error": "Each requirement needs a source sheet and view."}
            sheet = source.get("sheet")
            if sheet == "edit_instruction":
                valid_source = self.mode == "edit"
            else:
                valid_source = (type(sheet) is int and 1 <= sheet <= len(self.drawings))
            if not valid_source:
                return {"error": "Requirement source must be a declared sheet or this edit instruction."}
            status = entry.get("status")
            if status not in ("pending", "built", "checked", "blocked"):
                return {"error": "Choose pending, built, checked or blocked."}
            evidence = entry.get("evidence", "")
            if not isinstance(evidence, str) or (status in ("checked", "blocked") and not evidence.strip()):
                return {"error": "checked needs a concrete check summary; blocked needs its reason."}
            previous = inventory.get(entry["id"])
            try:
                checks = normalize_checks(entry.get("checks", previous.get("checks", []) if previous else []))
                dimension_ids = normalize_dimension_ids(entry.get("dimension_ids", previous.get("dimension_ids", []) if previous else []))
            except ValueError as exc:
                return {"error": str(exc)}
            history = list(previous.get("history", [])) if previous else []
            resolution = previous is not None and previous["status"] == "blocked" and status != "blocked"
            if resolution:
                if status == "checked":
                    return {"error": "Publish a blocked source resolution unresolved first, then reconcile its current saved checks."}
                if (not isinstance(entry.get("correction"), str) or not entry["correction"].strip()
                        or not evidence.strip()):
                    return {"error": "Leaving blocked requires an explicit sourced resolution explanation in correction and nonempty evidence."}
            if previous and (source != previous["source"] or entry["requirement"] != previous["requirement"]
                             or checks != previous.get("checks", []) or dimension_ids != previous.get("dimension_ids", [])
                             or resolution):
                correction = entry.get("correction")
                if not isinstance(correction, str) or not correction.strip():
                    return {"error": "Changing a requirement's source, meaning or check bindings requires a correction explanation. "
                            "Keep its source, text and checks stable for ordinary status updates."}
                if status == "checked":
                    return {"error": "Record the corrected requirement unresolved first, then check it again."}
                history.append({"source": previous["source"], "requirement": previous["requirement"],
                                "status": previous["status"], "evidence": previous["evidence"],
                                "checks": previous.get("checks", []), "correction": correction})
                if previous.get("dimension_ids"):
                    history[-1]["dimension_ids"] = previous["dimension_ids"]
            inventory[entry["id"]] = {"id": entry["id"], "source": dict(source),
                "requirement": entry["requirement"], "status": status, "evidence": evidence, "checks": checks,
                "geometry_revision": getattr(self, "_build_n", 0),
                "session_epoch": self._requirement_epoch, "history": history}
            if dimension_ids:
                inventory[entry["id"]]["dimension_ids"] = dimension_ids
        try:
            self._validate_requirement_entries(inventory)
            inputs = input_fingerprints(self.drawings, getattr(self, "input_step", None))
            if getattr(self, "_progress_inputs", None) is not None and inputs != self._progress_inputs:
                raise ValueError("Declared inputs changed; requirement readings cannot be reused")
        except (OSError, ValueError) as exc:
            return {"error": str(exc)}
        history = self.work / "requirements-history"
        if history.is_symlink():
            return {"error": "Requirement history must not be a symlink"}
        if inventory != previous_inventory or retry_publication:
            saved = {"schema_version": 1, "inputs": inputs, "entries": inventory}
            try:
                atomic_json(self.work / "requirements-state.json", dict(saved, committed=False))
            except (OSError, ValueError) as exc:
                from cadai.v11 import infrastructure_failure
                detail = "Cannot preserve the pending requirement update: " + f"{type(exc).__name__}: {exc}"
                self._requirements = inventory
                self._requirement_publication_failed = detail
                try:
                    infrastructure_failure.record(self.work, "requirement_inventory", detail,
                                                  details={"requirements": saved})
                except MemoryError:
                    raise
                except Exception as failure:
                    log(f"Cannot persist requirement publication failure: {failure}")
                    raise SystemExit(73) from failure
                return {"error": detail, "terminal_infrastructure_failure": True,
                        "note": "Preserve the checkpoint and attempted readings. Repair requirement persistence before continuing this draw."}
            history.mkdir(exist_ok=True)
            atomic_json(history / f"{time.time_ns()}.json", {
                "schema_version": 1, "inputs": inputs,
                "previous": previous_inventory, "current": inventory})
            atomic_json(self.work / "requirements.json", saved)
            atomic_json(self.work / "requirements-state.json", dict(saved, committed=True))
        self._requirements = inventory
        self._progress_inputs = inputs
        return self._completion_status()


    def _feature_ledger_hash(self):
        return hashlib.sha256(json.dumps(self.features, sort_keys=True,
                                         separators=(",", ":")).encode()).hexdigest()


    def _check_feature_sources(self, ledger, correction=None):
        sources = [feature["source"] for feature in ledger["features"]]
        if correction is not None:
            sources.append(correction["source"])
        for source in sources:
            sheet = source["sheet"]
            if (sheet == "edit_instruction" and self.mode != "edit"
                    or type(sheet) is int and sheet > len(self.drawings)):
                raise ValueError("Feature source must cite a declared drawing sheet or edit instruction.")
            if sheet == "edit_instruction" and not re.fullmatch(
                    r"[0-9a-f]{64}", os.environ.get("HARNESS_INSTRUCTION_SHA256", "")):
                raise ValueError("Edit-instruction feature readings require the driver's instruction identity.")


    def _section_ledger_hash(self):
        return hashlib.sha256(json.dumps(self.sections, sort_keys=True,
                                         separators=(",", ":")).encode()).hexdigest()


    def _check_section_sources(self, ledger, correction=None):
        sources = [section["source"] for section in ledger["sections"]]
        if correction is not None:
            sources.append(correction["source"])
        for source in sources:
            sheet = source["sheet"]
            if (sheet == "edit_instruction" and self.mode != "edit"
                    or type(sheet) is int and sheet > len(self.drawings)):
                raise ValueError("Section source must cite a declared drawing sheet or edit instruction.")
            if sheet == "edit_instruction" and not re.fullmatch(
                    r"[0-9a-f]{64}", os.environ.get("HARNESS_INSTRUCTION_SHA256", "")):
                raise ValueError("Edit-instruction section readings require the driver's instruction identity.")


    def _reading_data(self, args, key, expected):
        variable_key = key + "_variable"
        if (key in args) == (variable_key in args):
            raise ValueError(f"Supply exactly one of {key} or {variable_key}")
        if key in args:
            return args[key]
        variable = args[variable_key]
        if not isinstance(variable, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", variable):
            raise ValueError(f"{variable_key} must be a plain variable name")
        namespace = self.bd._resolve_session()._session.namespace
        if variable not in namespace or type(namespace[variable]) is not expected:
            raise ValueError(f"{variable_key} must name an existing source-reading {expected.__name__}")
        return json.loads(json.dumps(namespace[variable], allow_nan=False))


    def _record_sections(self, args):
        from cadai.v11.section_inventory import reconcile
        from cadai.v11.feature_inventory import validate_correction
        from cadai.v11.section_witness import validate_ledger
        from cadai.v11.session_state import input_fingerprints
        from cadai.v11.reading_publication import PendingReadingPublication, publish
        data = self._reading_data(args, "ledger", dict)
        incoming = validate_ledger(data)
        correction = validate_correction(args.get("correction"))
        self._check_section_sources(incoming, correction)
        pending = None
        previous = getattr(self, "sections", None)
        try:
            saved = self._read_section_inventory()
        except PendingReadingPublication as exc:
            pending = exc.state
            saved = {key: value for key, value in pending.items() if key not in ("committed", "events")}
            self._progress_inputs = saved["inputs"]
        if pending is not None or previous is None:
            previous = saved["ledger"] if saved is not None else None
        elif saved is None or saved["ledger"] != previous:
            raise ValueError("Section readings differ from this session; preserve the recorded inventory")
        if previous is not None:
            self._check_section_sources(previous)
        ledger, delta = reconcile(previous, incoming, correction=correction,
                                  retire=args.get("retire", []))
        inputs = input_fingerprints(self.drawings, self.input_step)
        if getattr(self, "_progress_inputs", None) is not None and inputs != self._progress_inputs:
            raise ValueError("Declared inputs changed; section readings cannot be reused.")
        history_path = None
        if delta["changed"] or pending is not None:
            record = {"previous": previous, "current": ledger, "changes": delta,
                      "correction": correction, "inputs": inputs} if delta["changed"] else None
            publication = publish(self.work, "section", {"schema_version": 1,
                                  "inputs": inputs, "ledger": ledger}, record, pending=pending)
            if publication.get("error"):
                self.sections = ledger
                return publication
            history_path = publication["history_file"]
            self._section_checks = None
            self._banked_section_checks = None
            self._requirement_epoch = time.time_ns()
        self.sections = ledger
        self._progress_inputs = inputs
        result = {"recorded": len(ledger["sections"]),
                "primitives": sum(len(section["primitives"]) for section in ledger["sections"]),
                "tangencies": sum(len(section["tangencies"]) for section in ledger["sections"]),
                "changes": delta, "history_file": history_path,
                "note": "Located section expectations are sourced readings. Check the geometry independently; the readings and section choices can still be wrong."}
        if delta["changed"] or pending is not None:
            result["banked_verification"] = self._check_recorded_bank("section")
        return result


    def _normalize_section_inventory(self, saved):
        from cadai.v11.section_witness import validate_ledger
        from cadai.v11.session_state import input_fingerprints
        if (not isinstance(saved, dict) or type(saved.get("schema_version")) is not int
                or saved["schema_version"] != 1):
            raise ValueError("Invalid saved section inventory")
        inputs = input_fingerprints(self.drawings, getattr(self, "input_step", None))
        if saved.get("inputs") != inputs or (getattr(self, "_progress_inputs", None) is not None
                                            and self._progress_inputs != inputs):
            raise ValueError("Declared inputs changed; cannot reuse prior section readings")
        ledger = validate_ledger(saved.get("ledger"))
        self._check_section_sources(ledger)
        return {"schema_version": 1, "inputs": inputs, "ledger": ledger}


    def _validate_section_history(self, record, inputs):
        from cadai.v11.feature_inventory import validate_correction
        from cadai.v11.section_inventory import reconcile
        if (not isinstance(record, dict) or set(record) != {"previous", "current", "changes", "correction", "inputs"}
                or record.get("inputs") != inputs):
            raise ValueError("Invalid section reading history")
        current = self._normalize_section_inventory({"schema_version": 1, "inputs": inputs,
                                                     "ledger": record.get("current")})["ledger"]
        previous = record.get("previous")
        if previous is not None:
            previous = self._normalize_section_inventory({"schema_version": 1, "inputs": inputs,
                                                          "ledger": previous})["ledger"]
        correction = validate_correction(record.get("correction"))
        self._check_section_sources(current, correction)
        changes = record.get("changes")
        if not isinstance(changes, dict):
            raise ValueError("Invalid section reading changes")
        merged, _ = reconcile(previous, current, correction=correction, retire=changes.get("retired", []))
        if merged != current:
            raise ValueError("Section history drops a recorded reading")


    def _read_section_inventory(self):
        from cadai.v11.reading_publication import read
        return read(self.work, "section", self._normalize_section_inventory,
                    self._validate_section_history, recorded=getattr(self, "sections", None) is not None)


    def _restore_section_inventory(self):
        from cadai.v11.reading_publication import PendingReadingPublication
        try:
            saved = self._read_section_inventory()
            if saved is None:
                return {"restored": False}
            previous = getattr(self, "sections", None)
            if previous is not None and saved["ledger"] != previous:
                raise ValueError("Section readings differ from this session; preserve the recorded inventory")
        except PendingReadingPublication as exc:
            self.sections = exc.state["ledger"]
            self._progress_inputs = exc.state["inputs"]
            self._section_checks = self._banked_section_checks = None
            return {"restored": True, "publication_pending": True,
                    "recorded": len(self.sections["sections"]),
                    "note": str(exc)}
        except (OSError, ValueError) as exc:
            return {"error": str(exc)}
        self.sections = saved["ledger"]
        self._progress_inputs = saved["inputs"]
        self._section_checks = None
        self._banked_section_checks = None
        return {"restored": True, "recorded": len(self.sections["sections"])}


    def _normalize_feature_inventory(self, saved):
        from cadai.v11.feature_witness import validate_ledger
        from cadai.v11.session_state import input_fingerprints
        if (not isinstance(saved, dict) or type(saved.get("schema_version")) is not int
                or saved.get("schema_version") != 1):
            raise ValueError("Invalid saved feature inventory")
        inputs = input_fingerprints(self.drawings, getattr(self, "input_step", None))
        if saved.get("inputs") != inputs or (getattr(self, "_progress_inputs", None) is not None
                                            and self._progress_inputs != inputs):
            raise ValueError("Declared inputs changed; cannot reuse prior feature readings")
        ledger = validate_ledger(saved.get("ledger"))
        self._check_feature_sources(ledger)
        baseline_frame = saved.get("baseline_frame")
        if baseline_frame is not None and baseline_frame != ledger["frame"]:
            raise ValueError("Protected baseline frame differs from the recorded feature frame")
        return {"schema_version": 1, "inputs": inputs, "ledger": ledger,
                "baseline_frame": baseline_frame}


    def _validate_feature_history(self, record, inputs):
        from cadai.v11.feature_inventory import reconcile, validate_correction
        if (not isinstance(record, dict) or set(record) != {"previous", "current", "changes", "correction", "inputs",
                                                          "baseline_frame_before", "baseline_frame_after"}
                or record.get("inputs") != inputs):
            raise ValueError("Invalid feature reading history")
        current = self._normalize_feature_inventory({"schema_version": 1, "inputs": inputs,
            "ledger": record.get("current"), "baseline_frame": record.get("baseline_frame_after")})
        previous = record.get("previous")
        if previous is not None:
            previous = self._normalize_feature_inventory({"schema_version": 1, "inputs": inputs,
                "ledger": previous, "baseline_frame": record.get("baseline_frame_before")})["ledger"]
        correction = validate_correction(record.get("correction"))
        self._check_feature_sources(current["ledger"], correction)
        if record.get("baseline_frame_before") is not None \
                and record.get("baseline_frame_before") != current["baseline_frame"] and correction is None:
            raise ValueError("Changing the protected baseline frame requires a drawing-sourced correction")
        changes = record.get("changes")
        if not isinstance(changes, dict):
            raise ValueError("Invalid feature reading changes")
        merged, _ = reconcile(previous, current["ledger"], correction=correction,
                              retire=changes.get("retired", []))
        if merged != current["ledger"]:
            raise ValueError("Feature history drops a recorded reading")


    def _read_feature_inventory(self):
        from cadai.v11.reading_publication import read
        return read(self.work, "feature", self._normalize_feature_inventory,
                    self._validate_feature_history, recorded=getattr(self, "features", None) is not None)


    def _restore_feature_inventory(self):
        from cadai.v11.reading_publication import PendingReadingPublication
        try:
            saved = self._read_feature_inventory()
            if saved is None:
                return {"restored": False}
            previous = getattr(self, "features", None)
            if previous is not None and (saved["ledger"] != previous
                    or saved["baseline_frame"] != getattr(self, "_baseline_frame", None)):
                raise ValueError("Feature readings differ from this session; preserve the recorded inventory")
        except PendingReadingPublication as exc:
            self.features = exc.state["ledger"]
            self._baseline_frame = exc.state["baseline_frame"]
            self._progress_inputs = exc.state["inputs"]
            self._feature_checks = self._banked_feature_checks = None
            return {"restored": True, "publication_pending": True,
                    "recorded": len(self.features["features"]), "note": str(exc)}
        except (OSError, ValueError) as exc:
            return {"error": str(exc)}
        self.features = saved["ledger"]
        self._baseline_frame = saved["baseline_frame"]
        self._progress_inputs = saved["inputs"]
        self._feature_checks = None
        self._banked_feature_checks = None
        return {"restored": True, "recorded": len(self.features["features"])}
