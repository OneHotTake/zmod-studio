# Driver API v1

The local server holds the inspected bytes, controls pairing and enforces review. An installed Python package can register a driver factory in its own pyproject.toml.

```toml
[project.entry-points."zmod_studio.drivers.v1"]
my_driver = "my_driver:open_driver"
```

Select it explicitly with `driver = "my_driver"` in a trusted local configuration. The factory takes a configuration dictionary and returns a pair containing a `Layout` and an object matching the `Driver` protocol in [drivers.py](zmod_studio/drivers.py). Use `model` for the displayed printer model. The `demo` and `zmod` names are reserved.

- `Layout(kind, count)` describes a single manual spool, shared-nozzle IFS or independent heads. The accepted kinds are `single`, `ifs` and `heads`. The limit is 16 inputs.
- `snapshot()` returns a fresh immutable `Snapshot`. Return one `Slot` per position, ordered from 1, including empty ones. T numbers are zero-based. Return explicit load status, material and six-digit RGB with a leading hash. Report progress as a fraction. Do not claim readiness if status is missing. Leave storage during active printing disabled unless you can verify the queue and device state.
- `upload(name, data)` must preserve the inspected bytes and use a unique filename. Return only after the device confirms storage without starting or queueing. Raise ValueError or OSError on ambiguous results. Never retry a write automatically. Avoid secrets in exceptions or logs.
- No driver may assume a fixed hostname, a particular user's settings or a universal hotend configuration. Do not use a driver to install software or edit slicer settings.
- Test with a local mock. Include sparse slots, absent sensors, conflicting colors, changing status, offline responses, timeouts and a repeated confirmation. Provide explicit evidence for each machine tested.

The built-in offline CLI check knows the standard model identifiers. Additional drivers use the HTTP inbox for preflight. Drivers execute with the local user's privileges. Review their code before installation.
