---
orphan: true
---

# Optional execution metadata

A workflow recipe describes functions and their connections. A function node
can also record a result and working directory from an earlier execution:

```json
{
  "id": 2,
  "type": "function",
  "value": "workflow.calculate_qe",
  "working_directory": "calculations/relax",
  "output": {"energy": -12.3, "files": ["result.xml"]}
}
```

`working_directory` is a string path associated with that function's execution.
A relative path is interpreted by the application importing or exporting the
workflow; this model does not resolve it or verify that the directory exists.
For a portable bundle, exporters should use paths relative to their bundle's
workflow file and document that convention.

`output` holds an optional captured result. Use JSON-serializable values when
exporting a workflow to JSON. Filenames in a result are ordinary strings; this
field does not attach the files.

Both fields default to `None`, so existing recipes remain valid. Standard model
serialization includes these defaults as JSON `null`; callers can request
`exclude_none=True` when exporting. Readers that ignore unknown fields can still
read the recipe, but may discard its execution metadata when re-exporting it.

Exporters can supply these fields when execution information is available. The
engine adapters do not populate them automatically, reuse a captured result,
or change the process directory because a field is present. A
`working_directory` **input node** still supplies an argument through an edge;
the function-node field records context separately.

For example, a data repository can use this context to associate a workflow step
with its calculation files. Resolving those files is the importing application's
responsibility.
