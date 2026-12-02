# Diagnostics

## Logging

Application, worker, and extension diagnostics are logged at INFO by default to
the platform-specific application-data directory under `logs/`. Logs are UTF-8
JSON Lines, with a separate file family per process/session, rotating at 10 MB
with five backups. Inactive sessions are pruned on startup/shutdown by age
(14 days), count (ten sessions), and total size (256 MB). Live-session file locks
protect running instances. The previous debug-trace flags and callbacks have been removed.

Enable debug logging and optional console output:

```bash
python -m visverity --log-level DEBUG --log-console
```

File logging remains enabled with or without a console. `--log-console` mirrors
logs to stderr when available; missing, closed, or disconnected console streams
do not interrupt file logging or extension sinks. Console availability depends
on packaging and launch method, not on PySide6 itself.

For opt-in performance tracing, see [Performance tracing](performance_tracing.md).

Enable detailed logging for a specific component without changing the global level:

```bash
python -m visverity --log-component visverity.sam=DEBUG
VISVERITY_LOG_LEVEL=DEBUG python -m visverity
```

## Reporting a bug

Open **File > Settings > Diagnostics** to toggle persistent debug logging,
open the logs folder, or export a local diagnostics ZIP. Explicit CLI/environment
log levels override the saved preference at startup. Component overrides remain
independent of the global debug toggle.

Choose **Export Diagnostics** and select a destination. Export runs in the
background and does not upload anything. The ZIP contains recent sanitized logs,
application/OS/Python/Qt/package versions, loaded ONNX execution providers, and
approved extension metadata. It does not collect project files, images,
annotations, prompts, environment variables, or machine/user names.

Native crash traces are excluded by default. Selecting **Include sanitized native
crash traces** requires confirmation; only sanitized stack/header lines are
included, never the raw files. Review any archive before sharing: automatic
redaction cannot guarantee that arbitrary free-text diagnostics contain no
sensitive information.

Export limits are twenty files, 2 MB per file and 20 MB total log payload, plus
a manifest capped at 1 MB. Malformed or partially written records are skipped.
Existing destination archives are replaced atomically only after export succeeds.

## Exception and crash capture

Capture is installed before `QApplication` construction. Unhandled Python and
thread exceptions retain tracebacks, and Qt messages use the shared logging
system. Fatal Qt messages flush pending diagnostics and are written synchronously
before Qt aborts. Capture restores the previous hooks on normal shutdown.

Supported native faults use `faulthandler` with a separate
`crash-PID-SESSION.log` file when an existing native handler is not already active.
These raw stack traces can contain identifying paths; use the sanitized opt-in
export rather than sharing raw files. Native crash capture is best effort, not a guarantee
for every driver fault or forced process termination. Fatal/unhandled capture
bypasses extension sinks to avoid running extension code during failure handling.

Installer and Oxen diagnostics use shared logging. Oxen worker stdout remains
reserved for its JSON protocol; stderr carries diagnostics captured by the parent.

SAM loading logs exceptions, CPU fallback failures, unexpected worker exits,
and timeouts rather than every loading step. Inference worker
diagnostics travel over stderr into the application log without affecting the
stdout control protocol. Timeout diagnostics include the worker state and recent
stderr.

## Extension Diagnostics

The host binds extension identity automatically. Use standard logging levels,
`exception()` inside an exception handler, and scalar structured fields:

```python
diagnostics = context.services.diagnostics
diagnostics.logger.info("Analysis started", extra={"fields": {"job_id": "analysis-1"}})
diagnostics.set_level("DEBUG", component="visverity.extensions.visverity.pro")
remove_sink = diagnostics.register_sink(on_log_event)
remove_provider = diagnostics.register_provider("version", lambda: {"version": "1.0"})
# Only after user approval, from a background worker:
diagnostics.export_bundle(destination)
```

Sinks receive immutable, sanitized events on the logging thread. They must return
promptly and must not access Qt widgets directly. A failing sink is disabled;
call the returned cleanup function to unregister it. Providers return small
dictionaries of scalar metadata and are called only on explicit export, in its
background worker. They must return promptly and must not access Qt widgets.
The host includes the extension's optional `version` attribute in the manifest,
or `unknown` when absent.

Provider export accepts `version`, `status`, `code`, `enabled`, `available`,
`count`, `duration_ms`, and fields ending in `_version`, `_count`, or `_enabled`.
String values must be short alphanumeric/version tokens, not arbitrary text.
Other fields are omitted. Registrations are limited to 32 providers and exported
contributions to 256 KB total. Unregister providers/sinks with their returned
cleanup functions when no longer needed. No automatic upload is implemented.

Do not log project contents, prompts, images, masks, credentials, or identifying
paths. Baseline redaction is defense in depth, not a guarantee that arbitrary
user text is safe. Pro sinks must not upload logs without explicit user consent.