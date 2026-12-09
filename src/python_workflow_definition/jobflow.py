from importlib import import_module
from inspect import isfunction
from typing import Any

import numpy as np
from jobflow import Flow, OutputReference, job

from python_workflow_definition.models import PythonWorkflowDefinitionWorkflow
from python_workflow_definition.shared import (
    EDGES_LABEL,
    NODES_LABEL,
    SOURCE_LABEL,
    SOURCE_PORT_LABEL,
    TARGET_LABEL,
    TARGET_PORT_LABEL,
    VERSION_LABEL,
    VERSION_NUMBER,
    convert_nodes_list_to_dict,
    get_dict,
    get_kwargs,
    get_list,
    get_result_edge,
    get_source_handles,
    remove_result,
    select_output,
    set_result_node,
    update_node_names,
)


def _get_function_dict(flow: Flow):
    return {j.uuid: j.function for j in flow.jobs}


def _get_nodes_dict(function_dict: dict):
    nodes_dict, nodes_mapping_dict = {}, {}
    for i, [k, v] in enumerate(function_dict.items()):
        nodes_dict[i] = v
        nodes_mapping_dict[k] = i

    return nodes_dict, nodes_mapping_dict


def _get_edge_from_dict(
    target: int, key: str, value_dict: dict, nodes_mapping_dict: dict
) -> dict:
    if len(value_dict["attributes"]) == 1:
        return {
            TARGET_LABEL: target,
            TARGET_PORT_LABEL: key,
            SOURCE_LABEL: nodes_mapping_dict[value_dict["uuid"]],
            SOURCE_PORT_LABEL: value_dict["attributes"][0][1],
        }
    else:
        return {
            TARGET_LABEL: target,
            TARGET_PORT_LABEL: key,
            SOURCE_LABEL: nodes_mapping_dict[value_dict["uuid"]],
            SOURCE_PORT_LABEL: None,
        }


def _get_edges_and_extend_nodes(
    flow_dict: dict, nodes_mapping_dict: dict, nodes_dict: dict
):
    edges_lst = []
    for j in flow_dict["jobs"]:
        for k, v in j["function_kwargs"].items():
            if (
                isinstance(v, dict)
                and "@module" in v
                and "@class" in v
                and "@version" in v
            ):
                edges_lst.append(
                    _get_edge_from_dict(
                        target=nodes_mapping_dict[j["uuid"]],
                        key=k,
                        value_dict=v,
                        nodes_mapping_dict=nodes_mapping_dict,
                    )
                )
            elif isinstance(v, dict) and any(
                isinstance(el, dict)
                and "@module" in el
                and "@class" in el
                and "@version" in el
                for el in v.values()
            ):
                node_dict_index = len(nodes_dict)
                nodes_dict[node_dict_index] = get_dict
                for kt, vt in v.items():
                    if (
                        isinstance(vt, dict)
                        and "@module" in vt
                        and "@class" in vt
                        and "@version" in vt
                    ):
                        edges_lst.append(
                            _get_edge_from_dict(
                                target=node_dict_index,
                                key=kt,
                                value_dict=vt,
                                nodes_mapping_dict=nodes_mapping_dict,
                            )
                        )
                    else:
                        if vt not in nodes_dict.values():
                            node_index = len(nodes_dict)
                            nodes_dict[node_index] = vt
                        else:
                            node_index = {str(tv): tk for tk, tv in nodes_dict.items()}[
                                str(vt)
                            ]
                        edges_lst.append(
                            {
                                TARGET_LABEL: node_dict_index,
                                TARGET_PORT_LABEL: kt,
                                SOURCE_LABEL: node_index,
                                SOURCE_PORT_LABEL: None,
                            }
                        )
                edges_lst.append(
                    {
                        TARGET_LABEL: nodes_mapping_dict[j["uuid"]],
                        TARGET_PORT_LABEL: k,
                        SOURCE_LABEL: node_dict_index,
                        SOURCE_PORT_LABEL: None,
                    }
                )
            elif isinstance(v, list) and any(
                isinstance(el, dict)
                and "@module" in el
                and "@class" in el
                and "@version" in el
                for el in v
            ):
                node_list_index = len(nodes_dict)
                nodes_dict[node_list_index] = get_list
                for kt, vt in enumerate(v):
                    if (
                        isinstance(vt, dict)
                        and "@module" in vt
                        and "@class" in vt
                        and "@version" in vt
                    ):
                        edges_lst.append(
                            _get_edge_from_dict(
                                target=node_list_index,
                                key=str(kt),
                                value_dict=vt,
                                nodes_mapping_dict=nodes_mapping_dict,
                            )
                        )
                    else:
                        if vt not in nodes_dict.values():
                            node_index = len(nodes_dict)
                            nodes_dict[node_index] = vt
                        else:
                            node_index = {str(tv): tk for tk, tv in nodes_dict.items()}[
                                str(vt)
                            ]
                        edges_lst.append(
                            {
                                TARGET_LABEL: node_list_index,
                                TARGET_PORT_LABEL: kt,
                                SOURCE_LABEL: node_index,
                                SOURCE_PORT_LABEL: None,
                            }
                        )
                edges_lst.append(
                    {
                        TARGET_LABEL: nodes_mapping_dict[j["uuid"]],
                        TARGET_PORT_LABEL: k,
                        SOURCE_LABEL: node_list_index,
                        SOURCE_PORT_LABEL: None,
                    }
                )
            else:
                if v not in nodes_dict.values():
                    node_index = len(nodes_dict)
                    nodes_dict[node_index] = v
                else:
                    node_index = {tv: tk for tk, tv in nodes_dict.items()}[v]
                edges_lst.append(
                    {
                        TARGET_LABEL: nodes_mapping_dict[j["uuid"]],
                        TARGET_PORT_LABEL: k,
                        SOURCE_LABEL: node_index,
                        SOURCE_PORT_LABEL: None,
                    }
                )
    return edges_lst, nodes_dict


def _resort_total_lst(total_dict: dict, nodes_dict: dict) -> dict:
    nodes_with_dep_lst = sorted(total_dict.keys())
    nodes_without_dep_lst = [k for k in nodes_dict if k not in nodes_with_dep_lst]
    ordered_lst: list = []
    total_new_dict: dict[Any, dict] = {}
    while len(total_new_dict) < len(total_dict):
        for ind in sorted(total_dict.keys()):
            connect = total_dict[ind]
            if ind not in ordered_lst:
                source_lst = [sd[SOURCE_LABEL] for sd in connect.values()]
                if all(
                    s in ordered_lst or s in nodes_without_dep_lst for s in source_lst
                ):
                    ordered_lst.append(ind)
                    total_new_dict[ind] = connect
    return total_new_dict


def _group_edges(edges_lst: list) -> dict:
    total_dict: dict[Any, dict] = {}
    for ed_major in edges_lst:
        target_id = ed_major[TARGET_LABEL]
        tmp_lst = []
        if target_id not in total_dict:
            for ed in edges_lst:
                if target_id == ed[TARGET_LABEL]:
                    tmp_lst.append(ed)
            total_dict[target_id] = get_kwargs(lst=tmp_lst)
    return total_dict


def _get_input_dict(nodes_dict: dict) -> dict:
    return {k: v for k, v in nodes_dict.items() if not isfunction(v)}


def _get_workflow(
    nodes_dict: dict, input_dict: dict, total_dict: dict, source_handles_dict: dict
) -> list:
    def get_attr_helper(obj, source_handle):
        if source_handle is None:
            return obj.output
        else:
            return getattr(obj.output, source_handle)

    memory_dict: dict[Any, Any] = {}
    for k, subdict in total_dict.items():
        v = nodes_dict[k]
        if isfunction(v):
            if k in source_handles_dict:
                fn = job(
                    method=v,
                    data=[el for el in source_handles_dict[k] if el is not None],
                )
            else:
                fn = job(method=v)
            kwargs = {
                kw: (
                    input_dict[vw[SOURCE_LABEL]]
                    if vw[SOURCE_LABEL] in input_dict
                    else get_attr_helper(
                        obj=memory_dict[vw[SOURCE_LABEL]],
                        source_handle=vw[SOURCE_PORT_LABEL],
                    )
                )
                for kw, vw in subdict.items()
            }
            memory_dict[k] = fn(**kwargs)
    return list(memory_dict.values())


def _get_item_from_tuple(input_obj, index, index_lst):
    if isinstance(input_obj, dict):
        return input_obj[index]
    else:
        return list(input_obj)[index_lst.index(index)]


def _get_declared_reference(
    edge: dict[str, Any],
    nodes: dict[int, dict[str, Any]],
    memory: dict[int, Any],
    selections: dict[tuple[int, str], Any],
    tasks: list[Any],
) -> Any:
    source: int = edge[SOURCE_LABEL]
    port: str | None = edge[SOURCE_PORT_LABEL]
    node: dict[str, Any] = nodes[source]
    if node["type"] == "input":
        return node["value"]
    result: Any = memory[source].output
    if port is None:
        return result
    outputs: dict[str, Any] | None = node.get("outputs")
    if outputs is None:
        return getattr(result, port)
    key: tuple[int, str] = (source, port)
    if key not in selections:
        selection: Any = job(select_output)(
            result=result, source_port=port, outputs=outputs
        )
        tasks.append(selection)
        selections[key] = selection.output
    return selections[key]


def _get_declared_workflow(workflow: dict[str, Any]) -> Flow:
    """Build selection jobs so extraction happens after references resolve."""
    result_edge: dict[str, Any] = get_result_edge(workflow_dict=workflow)
    content: dict[str, Any] = remove_result(workflow_dict=workflow)
    nodes: dict[int, dict[str, Any]] = {
        node["id"]: node for node in content[NODES_LABEL]
    }
    connections: dict[int, dict[str, Any]] = _group_edges(
        edges_lst=content[EDGES_LABEL]
    )
    for node_id, node in nodes.items():
        if node["type"] == "function":
            connections.setdefault(node_id, {})
    ordered: dict[int, dict[str, Any]] = _resort_total_lst(
        total_dict=connections, nodes_dict=nodes
    )
    memory: dict[int, Any] = {}
    selections: dict[tuple[int, str], Any] = {}
    tasks: list[Any] = []

    def reference(edge: dict[str, Any]) -> Any:
        return _get_declared_reference(
            edge=edge, nodes=nodes, memory=memory, selections=selections, tasks=tasks
        )

    for node_id, links in ordered.items():
        function_node: dict[str, Any] = nodes[node_id]
        if function_node["type"] != "function":
            continue
        module_name, function_name = function_node["value"].rsplit(".", 1)
        function: Any = getattr(import_module(module_name), function_name)
        kwargs: dict[str, Any] = {
            name: reference(edge=edge) for name, edge in links.items()
        }
        task: Any = job(function)(**kwargs)
        tasks.append(task)
        memory[node_id] = task
    output: Any = reference(edge=result_edge)
    return Flow(tasks, output=output)


def load_workflow_json(file_name: str) -> Flow:
    workflow: dict[str, Any] = PythonWorkflowDefinitionWorkflow.load_json_file(
        file_name=file_name
    )
    if any(node.get("outputs") is not None for node in workflow[NODES_LABEL]):
        return _get_declared_workflow(workflow=workflow)
    content = remove_result(workflow_dict=workflow)

    edges_new_lst = []
    for edge in content[EDGES_LABEL]:
        if edge[SOURCE_PORT_LABEL] is None:
            edges_new_lst.append(edge)
        else:
            edges_new_lst.append(
                {
                    TARGET_LABEL: edge[TARGET_LABEL],
                    TARGET_PORT_LABEL: edge[TARGET_PORT_LABEL],
                    SOURCE_LABEL: edge[SOURCE_LABEL],
                    SOURCE_PORT_LABEL: str(edge[SOURCE_PORT_LABEL]),
                }
            )

    nodes_new_dict = {}
    nodes_types_dict = {int(n["id"]): n["type"] for n in content[NODES_LABEL]}
    for k, v in convert_nodes_list_to_dict(nodes_list=content[NODES_LABEL]).items():
        if nodes_types_dict[int(k)] == "function" and isinstance(v, str) and "." in v:
            p, m = v.rsplit(".", 1)
            mod = import_module(p)
            nodes_new_dict[int(k)] = getattr(mod, m)
        else:
            nodes_new_dict[int(k)] = v

    source_handles_dict = get_source_handles(edges_lst=edges_new_lst)
    total_dict = _group_edges(edges_lst=edges_new_lst)
    input_dict = _get_input_dict(nodes_dict=nodes_new_dict)
    new_total_dict = _resort_total_lst(total_dict=total_dict, nodes_dict=nodes_new_dict)
    task_lst = _get_workflow(
        nodes_dict=nodes_new_dict,
        input_dict=input_dict,
        total_dict=new_total_dict,
        source_handles_dict=source_handles_dict,
    )
    return Flow(task_lst)


def _get_reference_selector(attributes: list[Any]) -> tuple[str, dict[str, Any]]:
    if not attributes:
        return "result", {"select": "whole"}
    if len(attributes) != 1:
        msg: str = (
            "Chained jobflow output references cannot be represented by one selector"
        )
        raise ValueError(msg)
    operation, key = attributes[0]
    if operation not in ("a", "i"):
        msg = "Unsupported jobflow output reference operation"
        raise ValueError(msg)
    if isinstance(key, str):
        return key, {"select": "name"}
    if type(key) is int and key >= 0:
        return f"index_{key}", {"select": "index", "index": key}
    msg = "Jobflow output indices must be non-negative integers"
    raise ValueError(msg)


def _declare_output_reference(
    reference: dict[str, Any],
    nodes_mapping: dict[str, int],
    outputs: dict[int, dict[str, Any]],
) -> None:
    port, selector = _get_reference_selector(attributes=reference["attributes"])
    source: int = nodes_mapping[reference["uuid"]]
    declarations: dict[str, Any] = outputs.setdefault(source, {})
    if port in declarations and declarations[port] != selector:
        msg: str = f"Jobflow output name collision on node {source}: '{port}'"
        raise ValueError(msg)
    declarations[port] = selector
    reference["attributes"] = [("a", port)]


def _declare_jobflow_references(
    value: Any,
    nodes_mapping: dict[str, int],
    outputs: dict[int, dict[str, Any]],
    depth: int = 0,
) -> None:
    if isinstance(value, dict) and value.get("@class") == "OutputReference":
        # The exporter supports direct kwargs and one list/dict aggregation level.
        max_reference_depth: int = 2
        if depth > max_reference_depth:
            msg: str = "Nested jobflow input references cannot be represented"
            raise ValueError(msg)
        _declare_output_reference(
            reference=value, nodes_mapping=nodes_mapping, outputs=outputs
        )
        return
    children: Any
    if isinstance(value, dict):
        children = value.values()
    elif isinstance(value, list):
        children = value
    else:
        return
    for item in children:
        _declare_jobflow_references(
            value=item, nodes_mapping=nodes_mapping, outputs=outputs, depth=depth + 1
        )


def _declare_jobflow_inputs(
    flow_dict: dict[str, Any],
    nodes_mapping: dict[str, int],
    outputs: dict[int, dict[str, Any]],
) -> None:
    for job_dict in flow_dict["jobs"]:
        if job_dict["function_args"]:
            msg: str = "Jobflow export requires keyword function arguments"
            raise ValueError(msg)
        _declare_jobflow_references(
            value=job_dict["function_kwargs"],
            nodes_mapping=nodes_mapping,
            outputs=outputs,
        )


def _set_jobflow_result(
    workflow: dict[str, Any],
    terminal: dict[str, Any] | None,
    outputs: dict[int, dict[str, Any]],
    nodes_mapping: dict[str, int],
) -> None:
    result_edge: dict[str, Any] = workflow[EDGES_LABEL][-1]
    if terminal is None:
        source: int = result_edge[SOURCE_LABEL]
        reverse_mapping: dict[int, str] = {v: k for k, v in nodes_mapping.items()}
        terminal = {"uuid": reverse_mapping[source], "attributes": []}
    _declare_output_reference(
        reference=terminal, nodes_mapping=nodes_mapping, outputs=outputs
    )
    result_edge[SOURCE_LABEL] = nodes_mapping[terminal["uuid"]]
    result_edge[SOURCE_PORT_LABEL] = terminal["attributes"][0][1]
    for node in workflow[NODES_LABEL]:
        if node["type"] == "function" and node["id"] in outputs:
            node["outputs"] = outputs[node["id"]]


def write_workflow_json(flow: Flow, file_name: str = "workflow.json"):
    flow_dict = flow.as_dict()
    function_dict = _get_function_dict(flow=flow)
    nodes_dict, nodes_mapping_dict = _get_nodes_dict(function_dict=function_dict)
    outputs: dict[int, dict[str, Any]] = {}
    _declare_jobflow_inputs(
        flow_dict=flow_dict, nodes_mapping=nodes_mapping_dict, outputs=outputs
    )
    if flow.output is not None and not isinstance(flow.output, OutputReference):
        msg: str = "Only a single jobflow OutputReference is supported as Flow.output"
        raise ValueError(msg)
    terminal: dict[str, Any] | None = (
        flow.output.as_dict() if isinstance(flow.output, OutputReference) else None
    )
    edges_lst, nodes_dict = _get_edges_and_extend_nodes(
        flow_dict=flow_dict,
        nodes_mapping_dict=nodes_mapping_dict,
        nodes_dict=nodes_dict,
    )

    nodes_store_lst = []
    for k, v in nodes_dict.items():
        if isfunction(v):
            nodes_store_lst.append(
                {"id": k, "type": "function", "value": v.__module__ + "." + v.__name__}
            )
        elif isinstance(v, np.ndarray):
            nodes_store_lst.append({"id": k, "type": "input", "value": v.tolist()})
        else:
            nodes_store_lst.append({"id": k, "type": "input", "value": v})

    workflow: dict[str, Any] = set_result_node(
        workflow_dict=update_node_names(
            workflow_dict={
                VERSION_LABEL: VERSION_NUMBER,
                NODES_LABEL: nodes_store_lst,
                EDGES_LABEL: edges_lst,
            }
        )
    )
    _set_jobflow_result(
        workflow=workflow,
        terminal=terminal,
        outputs=outputs,
        nodes_mapping=nodes_mapping_dict,
    )
    PythonWorkflowDefinitionWorkflow(**workflow).dump_json_file(
        file_name=file_name, indent=2
    )
