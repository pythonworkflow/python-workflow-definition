#!/usr/bin/env bash
set -euo pipefail

for source in "${@:?Pass *_notebook.py source paths}"; do
    output="${source%_notebook.py}.ipynb"
    jupytext --to notebook --output "$output" "$source"
    # Strip Jupytext's random cell IDs so regeneration is idempotent.
    python3 -c 'import json,sys; p=sys.argv[1]; nb=json.load(open(p)); [cell.pop("id", None) for cell in nb["cells"]]; nb["nbformat_minor"]=4; f=open(p, "w"); json.dump(nb, f, indent=1, sort_keys=True, ensure_ascii=False); f.write("\n"); f.close()' "$output"
done
