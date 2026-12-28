"""Plugin lifecycle manager: install, inspect, validate config, hot-toggle, restart, uninstall."""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import uuid
from pathlib import Path
from typing import Any

from .config import CATALOG_DIR, DEFAULT_PLUGIN_TIMEOUT_SEC, INSTALLED_DIR
from .db import Database
from .event_bus import EventBus
from .sandbox_host import PluginSandboxError, PluginSandboxHost

PLUGIN_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,48}$")
DEFAULT_PREINSTALLED = ("workspace-ops", "policy-guard")


class PluginValidationError(ValueError):
    pass


class PluginManager:
    def __init__(
        self,
        db: Database,
        sandbox: PluginSandboxHost,
        bus: EventBus,
        catalog_dir: Path | None = None,
        installed_dir: Path | None = None,
    ) -> None:
        self.db = db
        self.sandbox = sandbox
        self.bus = bus
        self.catalog_dir = (catalog_dir or CATALOG_DIR).resolve()
        self.installed_dir = (installed_dir or INSTALLED_DIR).resolve()
        self.installed_dir.mkdir(parents=True, exist_ok=True)

    # ---------- Manifest & Config Validation ----------
    def _load_and_validate_manifest(self, source_dir: Path) -> dict[str, Any]:
        if "\x00" in str(source_dir):
            raise PluginValidationError("Plugin path contains invalid NUL byte")
        if not source_dir.is_dir():
            raise PluginValidationError(f"Plugin directory not found: {source_dir}")
        manifest_path = source_dir / "manifest.json"
        if not manifest_path.is_file():
            raise PluginValidationError(f"Missing manifest.json in {source_dir}")
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise PluginValidationError(f"Invalid manifest.json: {exc}") from exc

        if not isinstance(manifest, dict):
            raise PluginValidationError("manifest.json must be a JSON object")

        for field in ("id", "name", "version", "kind", "entrypoint"):
            val = manifest.get(field)
            if not isinstance(val, str) or not val.strip():
                raise PluginValidationError(
                    f"manifest.json field '{field}' must be a non-empty string"
                )
        if not PLUGIN_ID_RE.match(str(manifest["id"])):
            raise PluginValidationError(
                f"Invalid plugin id '{manifest['id']}': use lowercase letters, digits, '-' or '_'"
            )
        if manifest["kind"] not in ("capability", "interceptor", "probe"):
            raise PluginValidationError(
                f"Unsupported plugin kind '{manifest['kind']}' (expected capability|interceptor|probe)"
            )

        if "timeout_sec" in manifest:
            tval = manifest["timeout_sec"]
            if (
                tval is None
                or isinstance(tval, bool)
                or not isinstance(tval, (int, float))
                or not math.isfinite(float(tval))
            ):
                raise PluginValidationError("manifest.json 'timeout_sec' must be a finite non-null number")
            if not (0.5 <= float(tval) <= 60.0):
                raise PluginValidationError("manifest.json 'timeout_sec' must be between 0.5 and 60.0")

        if "fail_mode" in manifest:
            if manifest["fail_mode"] not in ("fail_closed", "fail_open"):
                raise PluginValidationError("manifest.json 'fail_mode' must be 'fail_closed' or 'fail_open'")

        if "permissions" in manifest:
            perms = manifest["permissions"]
            if not isinstance(perms, dict):
                raise PluginValidationError("manifest.json 'permissions' must be a JSON object")
            for list_key in ("fs_read", "fs_write"):
                if list_key in perms:
                    lv = perms[list_key]
                    if not isinstance(lv, list) or not all(isinstance(x, str) for x in lv):
                        raise PluginValidationError(f"permissions.{list_key} must be a list of strings")
            for bool_key in ("allow_network", "allow_subprocess"):
                if bool_key in perms:
                    if not isinstance(perms[bool_key], bool):
                        raise PluginValidationError(f"permissions.{bool_key} must be a boolean")

        if "tools" in manifest:
            tools = manifest["tools"]
            if not isinstance(tools, list) or not all(
                isinstance(t, dict) and isinstance(t.get("name"), str) and t["name"].strip()
                for t in tools
            ):
                raise PluginValidationError("manifest.json 'tools' must be a list of tool objects with 'name'")

        if "hooks" in manifest:
            hooks = manifest["hooks"]
            if not isinstance(hooks, list) or not all(isinstance(h, str) for h in hooks):
                raise PluginValidationError("manifest.json 'hooks' must be a list of strings")

        if "config_schema" in manifest:
            cs = manifest["config_schema"]
            if not isinstance(cs, dict) or not all(isinstance(v, dict) for v in cs.values()):
                raise PluginValidationError("manifest.json 'config_schema' must be an object of field specs")
            allowed_types = ("boolean", "integer", "string", "string_list")
            for field_name, spec in cs.items():
                if not isinstance(field_name, str) or not field_name.strip():
                    raise PluginValidationError("config_schema field name must be a non-empty string")
                ftype = spec.get("type")
                if ftype not in allowed_types:
                    raise PluginValidationError(
                        f"config_schema.{field_name}.type must be one of {', '.join(allowed_types)}"
                    )
                if "min" in spec or "max" in spec:
                    if ftype != "integer":
                        raise PluginValidationError(
                            f"config_schema.{field_name} min/max is only valid for integer fields"
                        )
                    min_v = spec.get("min")
                    max_v = spec.get("max")
                    if "min" in spec and (isinstance(min_v, bool) or not isinstance(min_v, int)):
                        raise PluginValidationError(f"config_schema.{field_name}.min must be an integer")
                    if "max" in spec and (isinstance(max_v, bool) or not isinstance(max_v, int)):
                        raise PluginValidationError(f"config_schema.{field_name}.max must be an integer")
                    if "min" in spec and "max" in spec and min_v > max_v:
                        raise PluginValidationError(f"config_schema.{field_name}.min cannot exceed max")
                if "default" in spec:
                    dval = spec["default"]
                    if ftype == "boolean" and not isinstance(dval, bool):
                        raise PluginValidationError(f"config_schema.{field_name}.default must be a boolean")
                    elif ftype == "integer":
                        if isinstance(dval, bool) or not isinstance(dval, int):
                            raise PluginValidationError(f"config_schema.{field_name}.default must be an integer")
                        if "min" in spec and dval < spec["min"]:
                            raise PluginValidationError(f"config_schema.{field_name}.default must be >= min")
                        if "max" in spec and dval > spec["max"]:
                            raise PluginValidationError(f"config_schema.{field_name}.default must be <= max")
                    elif ftype == "string" and not isinstance(dval, str):
                        raise PluginValidationError(f"config_schema.{field_name}.default must be a string")
                    elif ftype == "string_list" and (
                        not isinstance(dval, list) or not all(isinstance(x, str) for x in dval)
                    ):
                        raise PluginValidationError(
                            f"config_schema.{field_name}.default must be a list of strings"
                        )

        entry = (source_dir / manifest["entrypoint"]).resolve()
        resolved_src = source_dir.resolve()
        if not entry.is_file() or os.path.commonpath([str(entry), str(resolved_src)]) != str(resolved_src):
            raise PluginValidationError(
                f"Invalid entrypoint '{manifest['entrypoint']}' (must exist inside plugin directory)"
            )
        # Reject any symlink inside the plugin package that escapes source_dir (I1/I2)
        for root_str, dirs, files in os.walk(resolved_src, followlinks=False):
            for item in list(dirs) + list(files):
                full = Path(root_str) / item
                if full.is_symlink():
                    target = full.resolve()
                    try:
                        inside = os.path.commonpath([str(target), str(resolved_src)]) == str(resolved_src)
                    except ValueError:
                        inside = False
                    if not inside:
                        raise PluginValidationError(
                            f"Symlink '{item}' escapes plugin package directory"
                        )
        return manifest

    def default_config_from_manifest(self, manifest: dict[str, Any]) -> dict[str, Any]:
        schema = manifest.get("config_schema") or {}
        return {k: v.get("default") for k, v in schema.items()}

    def validate_config(self, manifest: dict[str, Any], raw_config: dict[str, Any]) -> dict[str, Any]:
        schema = manifest.get("config_schema") or {}
        if not isinstance(raw_config, dict):
            raise PluginValidationError("Plugin config must be a JSON object")
        validated: dict[str, Any] = {}
        unknown_keys = set(raw_config.keys()) - set(schema.keys())
        if unknown_keys:
            raise PluginValidationError(f"Unknown config key(s): {', '.join(sorted(unknown_keys))}")

        for key, spec in schema.items():
            val = raw_config.get(key, spec.get("default"))
            ftype = spec.get("type", "string")
            if ftype == "boolean":
                if not isinstance(val, bool):
                    raise PluginValidationError(f"'{key}' must be a boolean")
                validated[key] = val
            elif ftype == "integer":
                if isinstance(val, bool) or not isinstance(val, int):
                    raise PluginValidationError(f"'{key}' must be an integer")
                if "min" in spec and val < spec["min"]:
                    raise PluginValidationError(f"'{key}' must be >= {spec['min']}")
                if "max" in spec and val > spec["max"]:
                    raise PluginValidationError(f"'{key}' must be <= {spec['max']}")
                validated[key] = val
            elif ftype == "string":
                if not isinstance(val, str):
                    raise PluginValidationError(f"'{key}' must be a string")
                if "\x00" in val:
                    raise PluginValidationError(f"'{key}' contains invalid NUL byte")
                if key == "writable_subdir":
                    cleaned_sub = val.strip()
                    if cleaned_sub:
                        if os.path.isabs(cleaned_sub) or ".." in Path(cleaned_sub).parts:
                            raise PluginValidationError(
                                "'writable_subdir' must be a safe relative subdirectory without '..'"
                            )
                validated[key] = val
            elif ftype == "string_list":
                if isinstance(val, str):
                    items = [x.strip() for x in val.split(",") if x.strip()]
                elif isinstance(val, list) and all(isinstance(x, str) for x in val):
                    items = [x.strip() for x in val if x.strip()]
                else:
                    raise PluginValidationError(
                        f"'{key}' must be a list of strings (or comma-separated string)"
                    )
                validated[key] = items
            else:
                validated[key] = val
        return validated

    # ---------- Startup Bootstrap ----------
    def reconcile_install_artifacts(self) -> list[dict[str, Any]]:
        """Idempotently reconcile leftover .staging_* and .backup_* directories on startup."""
        actions: list[dict[str, Any]] = []
        if not self.installed_dir.is_dir():
            return actions

        backups_by_plugin: dict[str, list[Path]] = {}
        for entry in sorted(self.installed_dir.iterdir()):
            name = entry.name
            if name.startswith(".staging_") and entry.is_dir():
                err_msg: str | None = None
                try:
                    shutil.rmtree(entry)
                except OSError as exc:
                    err_msg = str(exc)
                if not entry.exists():
                    rec = {"action": "staging_cleaned", "path": str(entry)}
                    actions.append(rec)
                    ev = self.db.append_event("PLUGIN_STAGING_CLEANED", rec, severity="warn")
                    self.bus.publish(ev)
                else:
                    rec = {
                        "action": "staging_clean_failed",
                        "path": str(entry),
                        "error": err_msg or "directory still exists after rmtree",
                    }
                    actions.append(rec)
                    ev = self.db.append_event("PLUGIN_STAGING_CLEAN_FAILED", rec, severity="error")
                    self.bus.publish(ev)
            elif name.startswith(".backup_") and entry.is_dir():
                # Format: .backup_<plugin_id>_<8hex>
                body = name[len(".backup_") :]
                if "_" in body:
                    plugin_id = body.rsplit("_", 1)[0]
                    backups_by_plugin.setdefault(plugin_id, []).append(entry)

        for plugin_id, entries in sorted(backups_by_plugin.items()):
            target = (self.installed_dir / plugin_id).resolve()
            if os.path.commonpath([str(target), str(self.installed_dir)]) != str(self.installed_dir):
                continue
            # Deterministically prefer newest backup by mtime (tie-break by name desc)
            ordered = sorted(
                entries,
                key=lambda p: (p.stat().st_mtime if p.exists() else 0.0, p.name),
                reverse=True,
            )
            for entry in ordered:
                if not target.exists():
                    try:
                        os.replace(entry, target)
                        rec = {
                            "action": "backup_restored",
                            "plugin_id": plugin_id,
                            "from": str(entry),
                            "to": str(target),
                        }
                        actions.append(rec)
                        ev = self.db.append_event("PLUGIN_BACKUP_RESTORED", rec, severity="warn")
                        self.bus.publish(ev)
                    except OSError as exc:
                        rec = {
                            "action": "backup_restore_failed",
                            "plugin_id": plugin_id,
                            "path": str(entry),
                            "error": str(exc),
                        }
                        actions.append(rec)
                        ev = self.db.append_event("PLUGIN_BACKUP_DETECTED", rec, severity="error")
                        self.bus.publish(ev)
                else:
                    flag_key = f"backup_detected:{entry.name}"
                    rec = {
                        "action": "backup_retained_for_inspection",
                        "plugin_id": plugin_id,
                        "path": str(entry),
                    }
                    ev = self.db.record_runtime_event_once_atomic(
                        flag_key, "PLUGIN_BACKUP_DETECTED", rec, severity="warn"
                    )
                    if ev is not None:
                        actions.append(rec)
                        self.bus.publish(ev)
        return actions

    async def bootstrap_defaults(self) -> None:
        """Pre-install workspace-ops and policy-guard on first run; keep rogue-probe in catalog."""
        self.reconcile_install_artifacts()
        existing = {p["id"] for p in self.db.list_plugins()}
        if not existing:
            for pid in DEFAULT_PREINSTALLED:
                src = self.catalog_dir / pid
                if src.is_dir():
                    await self.install_plugin(pid, enabled=True, emit_event=False)
        # Start all enabled plugins
        for p in self.db.list_plugins():
            if p["enabled"]:
                await self._start_plugin_safe(p)

    async def _start_plugin_safe(self, plugin: dict[str, Any]) -> None:
        timeout_sec = float(plugin["manifest"].get("timeout_sec", DEFAULT_PLUGIN_TIMEOUT_SEC))
        try:
            await self.sandbox.ensure_started(plugin["id"], Path(plugin["install_path"]), timeout_sec)
            self.db.update_plugin_runtime(plugin["id"], "RUNNING", None)
        except PluginSandboxError as exc:
            self.db.update_plugin_runtime(plugin["id"], "CRASHED", exc.message)

    # ---------- Catalog & Inspection ----------
    def list_catalog(self) -> list[dict[str, Any]]:
        installed_ids = {p["id"] for p in self.db.list_plugins()}
        items: list[dict[str, Any]] = []
        if self.catalog_dir.is_dir():
            for sub in sorted(self.catalog_dir.iterdir()):
                if not sub.is_dir() or not (sub / "manifest.json").is_file():
                    continue
                try:
                    m = self._load_and_validate_manifest(sub)
                    items.append(
                        {
                            "id": m["id"],
                            "name": m["name"],
                            "version": m["version"],
                            "kind": m["kind"],
                            "description": m.get("description", ""),
                            "source_path": str(sub.resolve()),
                            "permissions": m.get("permissions") or {},
                            "tools": [t["name"] for t in (m.get("tools") or [])],
                            "hooks": m.get("hooks") or [],
                            "installed": m["id"] in installed_ids,
                        }
                    )
                except PluginValidationError:
                    continue
        return items

    def enrich_plugin(self, plugin: dict[str, Any]) -> dict[str, Any]:
        w = self.sandbox.get_worker_info(plugin["id"])
        enriched = dict(plugin)
        enriched["pid"] = w["pid"]
        enriched["alive"] = w["alive"]
        enriched["isolation"] = w.get("isolation") or {}
        if plugin["enabled"]:
            enriched["runtime_status"] = (
                "RUNNING" if w["alive"] else (plugin["runtime_status"] or w["runtime_status"])
            )
        else:
            enriched["runtime_status"] = "STOPPED"
        if w["last_error"] and not enriched.get("last_error"):
            enriched["last_error"] = w["last_error"]
        return enriched

    def list_installed(self) -> list[dict[str, Any]]:
        return [self.enrich_plugin(p) for p in self.db.list_plugins()]

    def get_plugin(self, plugin_id: str) -> dict[str, Any] | None:
        p = self.db.get_plugin(plugin_id)
        return self.enrich_plugin(p) if p else None

    def get_plugin_snapshot(self) -> list[dict[str, Any]]:
        return [
            {
                "id": p["id"],
                "version": p["version"],
                "kind": p["kind"],
                "enabled": p["enabled"],
                "config_revision": p["config_revision"],
                "config": p["config"],
            }
            for p in self.db.list_plugins()
        ]

    def get_global_revision(self) -> int:
        return self.db.get_global_plugin_revision()

    def build_runtime_summary_text(self) -> str:
        """Compact summary injected into LLM context when plugins/policies change mid-session."""
        plugins = self.db.list_plugins()
        enabled_tools: list[str] = []
        disabled_names: list[str] = []
        policy_notes: list[str] = []
        for p in plugins:
            if not p["enabled"]:
                disabled_names.append(p["id"])
                continue
            for t in p["manifest"].get("tools") or []:
                enabled_tools.append(f"{t['name']}({p['id']})")
            if p["kind"] == "interceptor":
                cfg = p["config"]
                policy_notes.append(
                    f"{p['id']}(rev={p['config_revision']}): approval_for={cfg.get('require_approval_for', [])}, "
                    f"blocked={cfg.get('blocked_tools', [])}, redact_secrets={cfg.get('redact_secrets')}, "
                    f"quota={cfg.get('max_tool_calls_per_session')}"
                )
        return (
            "[Runtime Plugin/Policy Update] Active tools now available: "
            + (", ".join(enabled_tools) if enabled_tools else "NONE")
            + (f". Disabled plugins: {', '.join(disabled_names)}" if disabled_names else "")
            + (f". Active interceptors: {'; '.join(policy_notes)}" if policy_notes else ". Active interceptors: NONE")
            + ". Do NOT call tools from disabled/uninstalled plugins."
        )

    def get_active_tools(self) -> list[dict[str, Any]]:
        tools: list[dict[str, Any]] = []
        for p in self.db.list_plugins():
            if not p["enabled"]:
                continue
            for t in p["manifest"].get("tools") or []:
                tools.append(
                    {
                        "plugin_id": p["id"],
                        "plugin": p,
                        "tool": t,
                    }
                )
        return tools

    def find_tool_owner(self, tool_name: str) -> dict[str, Any] | None:
        for p in self.db.list_plugins():
            if not p["enabled"]:
                continue
            for t in p["manifest"].get("tools") or []:
                if t["name"] == tool_name:
                    return p
        return None

    def get_active_interceptors(self, hook_name: str) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for p in self.db.list_plugins():
            if not p["enabled"]:
                continue
            if hook_name in (p["manifest"].get("hooks") or []):
                result.append(p)
        return result

    # ---------- Record Hot-Swap on Active Sessions ----------
    def _notify_active_sessions_mutated(
        self, event_type: str, payload: dict[str, Any], severity: str = "info"
    ) -> None:
        # Global event
        ev = self.db.append_event(event_type, payload, session_id=None, severity=severity)
        self.bus.publish(ev)

        # Also snapshot active sessions so mid-task hot-swaps are preserved in their timelines & checkpoints
        snap = self.get_plugin_snapshot()
        for sid in self.db.list_active_session_ids():
            sess = self.db.get_session(sid)
            if not sess:
                continue
            _, emitted = self.db.save_checkpoint_atomic(
                sid,
                status=sess["status"],
                current_step=sess["current_step"],
                tool_calls_used=sess["tool_calls_used"],
                messages=sess["messages"],
                pending_queue=sess["pending_queue"],
                active_plugin_revision=sess["active_plugin_revision"],
                phase="PLUGIN_MUTATED",
                plugin_snapshot=snap,
                error_message=sess["error_message"],
                extra_events=[(event_type, payload, severity)],
            )
            for sev_ev in emitted:
                self.bus.publish(sev_ev)

    # ---------- Lifecycle Operations ----------
    async def install_plugin(
        self,
        source: str,
        *,
        enabled: bool = True,
        emit_event: bool = True,
    ) -> dict[str, Any]:
        if not source or "\x00" in source:
            raise PluginValidationError("Invalid plugin source path")
        # Accept either catalog ID (e.g. "rogue-probe") or an explicit local directory path
        try:
            candidate = (self.catalog_dir / source).resolve()
            in_catalog = os.path.commonpath([str(candidate), str(self.catalog_dir)]) == str(self.catalog_dir)
            if in_catalog and candidate.is_dir() and candidate != self.catalog_dir:
                source_dir = candidate
            else:
                source_dir = Path(source).expanduser().resolve()
        except (ValueError, OSError) as exc:
            raise PluginValidationError(f"Malformed plugin source path: {exc}") from exc
        manifest = self._load_and_validate_manifest(source_dir)
        plugin_id = manifest["id"]
        default_cfg = self.default_config_from_manifest(manifest)
        validated_cfg = self.validate_config(manifest, default_cfg)

        dest_dir = (self.installed_dir / plugin_id).resolve()
        if os.path.commonpath([str(dest_dir), str(self.installed_dir)]) != str(self.installed_dir):
            raise PluginValidationError("Install destination escapes installed_plugins directory")

        # Stop any prior worker before replacing files
        await self.sandbox.stop_plugin(plugin_id)

        # Staged copy -> atomic swap with rollback so failed replacement never corrupts prior install
        nonce = uuid.uuid4().hex[:8]
        stage_dir = self.installed_dir / f".staging_{plugin_id}_{nonce}"
        backup_dir = self.installed_dir / f".backup_{plugin_id}_{nonce}"
        swapped_old = False
        swapped_new = False
        committed = False
        backup_preserved = False
        try:
            shutil.copytree(source_dir, stage_dir)
            if dest_dir.exists():
                os.replace(dest_dir, backup_dir)
                swapped_old = True
            os.replace(stage_dir, dest_dir)
            swapped_new = True

            plugin = self.db.upsert_plugin(
                plugin_id=plugin_id,
                name=manifest["name"],
                version=manifest["version"],
                kind=manifest["kind"],
                install_path=str(dest_dir),
                manifest=manifest,
                enabled=enabled,
                config=validated_cfg,
            )
            committed = True
        except Exception as exc:
            if stage_dir.exists():
                shutil.rmtree(stage_dir, ignore_errors=True)
            # If new files were already swapped into dest_dir (e.g. DB upsert failed), remove failed new dir before restore
            if swapped_new and dest_dir.exists():
                shutil.rmtree(dest_dir, ignore_errors=True)
            restore_err: OSError | None = None
            if swapped_old and backup_dir.exists() and not dest_dir.exists():
                try:
                    os.replace(backup_dir, dest_dir)
                except OSError as r_exc:
                    restore_err = r_exc
                    backup_preserved = True
            if restore_err is not None:
                raise PluginValidationError(
                    f"Failed to install plugin cleanly ({exc}) and automatic restore failed ({restore_err}); "
                    f"previous installation preserved at backup path '{backup_dir}'"
                ) from exc
            raise PluginValidationError(f"Failed to stage plugin files cleanly: {exc}") from exc
        finally:
            # Only purge backup_dir after full commit (or clean restore); NEVER destroy preserved backup on dual failure
            if committed and not backup_preserved and backup_dir.exists():
                shutil.rmtree(backup_dir, ignore_errors=True)

        if enabled:
            await self._start_plugin_safe(plugin)

        enriched = self.get_plugin(plugin_id)
        assert enriched is not None
        if emit_event:
            self._notify_active_sessions_mutated(
                "PLUGIN_INSTALLED",
                {
                    "plugin_id": plugin_id,
                    "name": manifest["name"],
                    "version": manifest["version"],
                    "kind": manifest["kind"],
                    "enabled": enabled,
                },
            )
        return enriched

    async def toggle_plugin(self, plugin_id: str, enabled: bool) -> dict[str, Any]:
        plugin = self.db.get_plugin(plugin_id)
        if not plugin:
            raise PluginValidationError(f"Plugin '{plugin_id}' is not installed")
        updated = self.db.update_plugin_enabled(plugin_id, enabled)
        assert updated is not None
        if enabled:
            await self._start_plugin_safe(updated)
        else:
            await self.sandbox.stop_plugin(plugin_id)
            self.db.update_plugin_runtime(plugin_id, "STOPPED", None)

        enriched = self.get_plugin(plugin_id)
        assert enriched is not None
        self._notify_active_sessions_mutated(
            "PLUGIN_TOGGLED",
            {
                "plugin_id": plugin_id,
                "enabled": enabled,
                "config_revision": enriched["config_revision"],
            },
        )
        return enriched

    async def update_config(self, plugin_id: str, raw_config: dict[str, Any]) -> dict[str, Any]:
        plugin = self.db.get_plugin(plugin_id)
        if not plugin:
            raise PluginValidationError(f"Plugin '{plugin_id}' is not installed")
        validated = self.validate_config(plugin["manifest"], raw_config)
        updated = self.db.update_plugin_config(plugin_id, validated)
        assert updated is not None
        enriched = self.get_plugin(plugin_id)
        assert enriched is not None
        self._notify_active_sessions_mutated(
            "PLUGIN_CONFIG_UPDATED",
            {
                "plugin_id": plugin_id,
                "config": validated,
                "config_revision": enriched["config_revision"],
            },
        )
        return enriched

    async def restart_plugin(self, plugin_id: str) -> dict[str, Any]:
        plugin = self.db.get_plugin(plugin_id)
        if not plugin:
            raise PluginValidationError(f"Plugin '{plugin_id}' is not installed")
        if not plugin["enabled"]:
            raise PluginValidationError(f"Cannot restart disabled plugin '{plugin_id}'; enable it first")
        timeout_sec = float(plugin["manifest"].get("timeout_sec", DEFAULT_PLUGIN_TIMEOUT_SEC))
        try:
            await self.sandbox.restart_plugin(plugin_id, Path(plugin["install_path"]), timeout_sec)
            self.db.update_plugin_runtime(plugin_id, "RUNNING", None)
        except PluginSandboxError as exc:
            self.db.update_plugin_runtime(plugin_id, "CRASHED", exc.message)
        enriched = self.get_plugin(plugin_id)
        assert enriched is not None
        self._notify_active_sessions_mutated(
            "PLUGIN_RESTARTED",
            {"plugin_id": plugin_id, "runtime_status": enriched["runtime_status"], "pid": enriched["pid"]},
        )
        return enriched

    async def uninstall_plugin(self, plugin_id: str) -> bool:
        plugin = self.db.get_plugin(plugin_id)
        if not plugin:
            raise PluginValidationError(f"Plugin '{plugin_id}' is not installed")
        await self.sandbox.stop_plugin(plugin_id)
        install_path = Path(plugin["install_path"]).resolve()
        if (
            install_path.exists()
            and os.path.commonpath([str(install_path), str(self.installed_dir)]) == str(self.installed_dir)
            and install_path != self.installed_dir
        ):
            shutil.rmtree(install_path, ignore_errors=True)
        deleted = self.db.delete_plugin(plugin_id)
        self._notify_active_sessions_mutated(
            "PLUGIN_UNINSTALLED",
            {"plugin_id": plugin_id, "name": plugin["name"]},
            severity="warn",
        )
        return deleted
