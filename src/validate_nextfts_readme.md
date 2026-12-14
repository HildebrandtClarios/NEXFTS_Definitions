---
title: "NEXFTS Validator"
description: "Usage instructions for the standalone and Python NEXFTS validator."
document_type: "How-to"
audience:
  - "NEXFTS users"
language:
  - "en-GB"
version: "1.0.0"
status: "draft"
owner: "Requirements Engineering"
author: "Torsten Hildebrandt"
ai_assisted: true
created: "2026-12-14"
updated: "2026-12-14"
review_cycle: "on-demand"
tags:
  - "NEXFTS"
  - "validation"
  - "JSON Schema"
copyright: "Copyright 2021-2026, Clarios"
credits: []
license: "proprietary / Clarios"
maintainer: "Torsten Hildebrandt"
email: "torsten.hildebrandt@clarios.com"
jira: ""
---

# NEXFTS Validator

The NEXFTS Validator checks YAML files against the NEXFTS JSON Schema.

## Standalone executable

Only the executable is required:

```text
.\dist\nexfts_validate.exe
```

Validate one or more YAML files:

```powershell
.\dist\nexfts_validate.exe file1.yaml file2.yaml
```

The executable contains a bundled schema and reports its version with:

```powershell
.\dist\nexfts_validate.exe --help
```

Use an external schema instead:

```powershell
.\dist\nexfts_validate.exe --schema .\schema\nexfts.schema.json file1.yaml
```

## Python script

Share the validator script and schema with the required Python packages:

```text
.\src\validate_nextfts.py
.\schema\nexfts.schema.json
.\src\requirements.txt
```

Install the dependencies:

```powershell
python -m pip install -r .\src\requirements.txt
```

Minimal `requirements.txt`:

```text
jsonschema
ruamel.yaml
```

Run the validator:

```powershell
python .\src\validate_nextfts.py --schema .\schema\nexfts.schema.json --yaml file1.yaml
```

## Options

- `--schema`, `-s`: JSON Schema file.
- `--yaml`, `-y`: NEXFTS YAML file.
- `--quiet`, `-q`: Print only OK or FAIL.
- `--json`: Return validation errors as JSON.

Exit codes:

- `0`: Valid
- `1`: Validation error
- `2`: File or usage error

