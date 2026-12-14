# NEXFTS-Schema - CHANGELOG

## Schema 0.4.0 (2026-12-07)

### Fixed

- Validate `limit.current` as an object with optional `operator`, numeric `value`,
  and `unit` (`A` or `mA`), as specified in the syntax reference.

### Migration from 0.3.0

- Validate existing files before updating `nexfts_schema_version` to `"0.4.0"`.
  Invalid `limit.current` values previously accepted as extensions now fail
  validation. This is a documented incompatible change during 0.x development.

---

## Schema 0.3.0 (2026-06-22)

### New features

- **New step type `pause`:** Planned test interruption for manual operations
  (e.g. weighing, visual inspection, sensor recalibration). The test system
  holds until the operator confirms continuation. Mapped to Digatron `INT`
  (Interrupt Operator). Required field: `comment`.
- **`rest` supports optional `limit`:** Rest steps can now carry a `limit` block
  with voltage monitoring and/or `goto`. This enables early abort on voltage
  drop (e.g. cell failure detection) and conditional branching during rest phases.

### Bugfixes

- **Expression rendering in Global Values table:** Fixed `ValueError` when
  `global_values.value` contains a string expression – both export tools
  (`nexfts_to_digatron.py`, `nexfts_to_markdown.py`) now use the resolved
  numeric value for the documentation table.

### Migration from 0.2.0

- Update `nexfts_schema_version` in all YAML files from `"0.2.0"` to `"0.3.0"`.
- No breaking changes – all 0.2.0 files remain valid under 0.3.0.

---

## Schema 0.2.0 (2026-06-22)

### New features

- **`global_values.value` supports expressions:** The `value` field now accepts
  string expressions referencing other `global_values` keys
  (e.g. `"(0.02 * Cn - 0.083) / 48 * 3600"`). The tooling resolves them
  iteratively at export time.
- **`global_values.unit` includes time units:** Allowed units extended to
  `"A"`, `"V"`, `"Ah"`, `"s"`, `"seconds"`, `"min"`, `"minutes"`, `"h"`, `"hours"`,
  enabling duration-type global values (e.g. computed discharge times).
- **`duration.value` supports expressions:** Like `current.value` and
  `voltage.value`, `duration.value` now also accepts string expressions
  referencing `global_values` keys (e.g. `"1 + tDCH"`).

### Migration from 0.1.1

- Update `nexfts_schema_version` in all YAML files from `"0.1.1"` to `"0.2.0"`.
- No breaking changes – all 0.1.1 files remain valid under 0.2.0.
