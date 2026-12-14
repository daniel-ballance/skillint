---
name: script-deps-manifests
description: Use when checking Python dependencies against package declarations.
compatibility: Requires python_magic.
---
# Check package declarations

Install `google_api_python_client` and `body-package`, then run [the check](scripts/check.py).
The dependencies are listed in [pyproject.toml](pyproject.toml) and [requirements.txt](requirements.txt).
