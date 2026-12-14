---
title: "NEXFTS to Digatron"
description: "Usage instructions for converting NEXFTS YAML files to Digatron Markdown and skill files."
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
  - "Digatron"
  - "conversion"
copyright: "Copyright 2021-2026, Clarios"
credits: []
license: "proprietary / Clarios"
maintainer: "Torsten Hildebrandt"
email: "torsten.hildebrandt@clarios.com"
jira: ""
---

# NEXFTS to Digatron

The converter transforms a NEXFTS YAML test sequence into:

- A Markdown table (`.md`)
- A Digatron importable skill file (`.txt`)

It does not validate the YAML against the NEXFTS JSON Schema. Validate the YAML first.

## Standalone executable

```powershell
.\dist\nexfts_to_digatron.exe -y input.yaml -o output_base
```

This creates:

```text
output_base.md
output_base.txt
```

Use English Digatron operators:

```powershell
.\dist\nexfts_to_digatron.exe -y input.yaml -o output_base -l EN
```

Print the Markdown to the console without creating files:

```powershell
.\dist\nexfts_to_digatron.exe -y input.yaml
```

Copy the Digatron table directly to the Windows clipboard:

```powershell
.\dist\nexfts_to_digatron.exe -y input.yaml -c
```

## Python script

Install the required package:

```powershell
python -m pip install pyyaml
```

Run the script:

```powershell
python .\src\nexfts_to_digatron.py -y input.yaml -o output_base
```

For clipboard support on Windows, install `pywin32`:

```powershell
python -m pip install pywin32
```

## Options

- `-y`, `--yaml`: NEXFTS YAML input file.
- `-o`, `--output`: Output base path. The `.md` and `.txt` extensions are added automatically.
- `-l`, `--language`: Digatron operator language, `DE` or `EN`; default: `DE`.
- `-c`, `--clipboard`: Copy the 12-column Digatron table to the Windows clipboard.

Exit codes:

- `0`: Conversion successful.
- `2`: Input file not found or YAML parsing error.

