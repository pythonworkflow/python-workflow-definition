from concurrent.futures import Executor
from importlib import import_module
from inspect import isfunction
from typing import Any

from python_workflow_definition.models import PythonWorkflowDefinitionWorkflow
from python_workflow_definition.purepython import group_edges, resort_total_lst
from python_workflow_definition.shared import (
    EDGES_LABEL,
    NODES_LABEL,
    SOURCE_LABEL,
    SOURCE_PORT_LABEL,
    convert_nodes_list_to_dict,
    get_result_edge,
    remove_result,
    select_output,
)


def get_item(obj, key):
    return obj[key]


def _get_value(
    result_dict: dict[int, Any],
    nodes_new_dict: dict[int, Any],
    link_dict: dict[str, Any],
    exe: Executor,
    outputs: dict[int, dict[str, Any] | None],
) -> Any:
    source, source_handle = link_dict[SOURCE_LABEL], link_dict[SOURCE_PORT_LABEL]
    if source in result_dict:
        result = result_dict[source]
    elif source in nodes_new_dict:
        result = nodes_new_dict[source]
    else:
        raise KeyError()
    if source_handle is None:
        return result
    elif outputs.get(source) is None:
        return exe.submit(get_item, obj=result, key=source_handle)
    else:
        return exe.submit(
            select_output,
            result=result,
            source_port=source_handle,
            outputs=outputs.get(source),
        )


def load_workflow_json(file_name: str, exe: Executor):
    workflow: dict[str, Any] = PythonWorkflowDefinitionWorkflow.load_json_file(
        file_name=file_name
    )
    result_edge: dict[str, Any] = get_result_edge(workflow_dict=workflow)
    content: dict[str, Any] = remove_result(workflow_dict=workflow)

    outputs: dict[int, dict[str, Any] | None] = {
        node["id"]: node.get("outputs") for node in content[NODES_LABEL]
    }
    edges_new_lst = content[EDGES_LABEL]
    nodes_new_dict = {}

    nodes_types_dict = {int(n["id"]): n["type"] for n in content[NODES_LABEL]}
    for k, v in convert_nodes_list_to_dict(nodes_list=content[NODES_LABEL]).items():
        if nodes_types_dict[int(k)] == "function" and isinstance(v, str) and "." in v:
            p, m = v.rsplit(".", 1)
            mod = import_module(p)
            nodes_new_dict[int(k)] = getattr(mod, m)
        else:
            nodes_new_dict[int(k)] = v

    total_lst = group_edges(edges_new_lst) if edges_new_lst else []
    targets: set[int] = {entry[0] for entry in total_lst}
    total_lst.extend(
        (node_id, {})
        for node_id, node_type in nodes_types_dict.items()
        if node_type == "function"
        and outputs.get(node_id) is not None
        and node_id not in targets
    )
    total_new_lst = resort_total_lst(total_lst=total_lst, nodes_dict=nodes_new_dict)

    result_dict: dict[Any, Any] = {}
    for lst in total_new_lst:
        node = nodes_new_dict[lst[0]]
        if isfunction(node):
            kwargs = {
                k: _get_value(
                    result_dict=result_dict,
                    nodes_new_dict=nodes_new_dict,
                    link_dict=v,
                    outputs=outputs,
                    exe=exe,
                )
                for k, v in lst[1].items()
            }
            result_dict[lst[0]] = exe.submit(node, **kwargs)

    return _get_value(
        result_dict=result_dict,
        nodes_new_dict=nodes_new_dict,
        link_dict=result_edge,
        outputs=outputs,
        exe=exe,
    )
