#!/usr/bin/env bash
set -euo pipefail

# Regenerate every paired notebook. Deterministic output (cell IDs stripped
# in generate-notebooks.sh) makes this byte-stable when nothing changed.
bash "$(dirname "$0")/generate-notebooks.sh" example_workflows/*/*_notebook.py

# pre-commit does not report newly created files as modified, so fail here
# when regeneration recreated a paired notebook (e.g. after a staged
# deletion) and let the user stage it.
if git status --porcelain -- "example_workflows/*/*.ipynb" | grep "^??" | grep -qv "_out\.ipynb$"; then
    echo "Paired notebooks were recreated; stage them with git add." >&2
    exit 1
fi
