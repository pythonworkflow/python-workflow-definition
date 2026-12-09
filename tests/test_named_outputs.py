"""Named selectors are explicit across schema, execution, and jobflow export."""

import json
from importlib import import_module
from pathlib import Path
from typing import Any

import pytest
import test_output_selection
from executorlib import SingleNodeExecutor
from jobflow import Flow, JobStore, job
from jobflow.managers.local import run_locally
from maggma.stores import MemoryStore
from pydantic import ValidationError

from python_workflow_definition import executorlib, jobflow, purepython
from python_workflow_definition.models import (
    PythonWorkflowDefinitionEdge,
    PythonWorkflowDefinitionFunctionNode,
    PythonWorkflowDefinitionWorkflow,
)
from python_workflow_definition.shared import get_dict

helper_module: Any = test_output_selection.helper_module
write_workflow = test_output_selection.write_workflow


@pytest.fixture(params=["purepython", "executorlib", "jobflow"])
def execute_named(request):
    def execute(file_name):
        if request.param == "purepython":
            return purepython.load_workflow_json(file_name=file_name)
        if request.param == "executorlib":
            with SingleNodeExecutor(max_workers=1) as executor:
                return executorlib.load_workflow_json(
                    file_name=file_name, exe=executor
                ).result()
        flow: Flow = jobflow.load_workflow_json(file_name=file_name)
        store: JobStore = JobStore(MemoryStore())
        run_locally(flow, store=store, ensure_success=True)
        return flow.output.resolve(store)

    return request.param, execute


def named_workflow(module, function, outputs, port):
    return {
        "version": "0.1.0",
        "nodes": [
            {"id": 0, "type": "input", "name": "x", "value": 10},
            {
                "id": 1,
                "type": "function",
                "value": f"{module}.{function}",
                "outputs": outputs,
            },
            {"id": 2, "type": "function", "value": f"{module}.double"},
            {"id": 3, "type": "output", "name": "result"},
        ],
        "edges": [
            {"source": 0, "target": 1, "targetPort": "x"},
            {"source": 1, "sourcePort": port, "target": 2, "targetPort": "x"},
            {"source": 2, "target": 3},
        ],
    }


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(
            ("pair", {"product": {"select": "index", "index": 0}}, "product", 40),
            id="tuple-index",
        ),
        pytest.param(
            ("sequence", {"quotient": {"select": "index", "index": 1}}, "quotient", 10),
            id="list-index",
        ),
        pytest.param(
            ("dictionary", {"value": {"select": "name"}}, "value", 20),
            id="dictionary-name",
        ),
        pytest.param(
            ("misleading_annotation", {"value": {"select": "name"}}, "value", 20),
            id="annotation-ignored",
        ),
        pytest.param(
            ("double", {"result": {"select": "whole"}}, "result", 40), id="whole-scalar"
        ),
    ],
)
@pytest.mark.parametrize("terminal", [False, True])
def test_named_outputs_execution(
    execute_named, helper_module, tmp_path, case, terminal
):
    _, execute = execute_named
    function, outputs, port, expected = case
    workflow: dict[str, Any] = named_workflow(
        module=helper_module, function=function, outputs=outputs, port=port
    )
    if terminal:
        # Keep the consumer: terminal selection must not mean last-job selection.
        workflow["edges"][-1].update(source=1, sourcePort=port)
        expected /= 2
    assert (
        execute(file_name=write_workflow(tmp_path=tmp_path, workflow=workflow))
        == expected
    )


@pytest.mark.parametrize("port", ["result", None])
@pytest.mark.parametrize("function", ["pair", "dictionary"])
def test_whole_aggregate(execute_named, helper_module, tmp_path, port, function):
    backend, execute = execute_named
    workflow: dict[str, Any] = named_workflow(
        module=helper_module,
        function=function,
        outputs={"result": {"select": "whole"}},
        port=port,
    )
    workflow["nodes"].pop(2)
    workflow["edges"].pop(1)
    workflow["edges"][-1].update(source=1, sourcePort=port)
    expected: Any = {"value": 10} if function == "dictionary" else (20, 5)
    if backend == "jobflow" and function == "pair":
        expected = [20, 5]  # JobStore serializes tuples as JSON arrays.
    assert (
        execute(file_name=write_workflow(tmp_path=tmp_path, workflow=workflow))
        == expected
    )


def test_zero_argument_function(execute_named, helper_module, tmp_path):
    _, execute = execute_named
    workflow: dict[str, Any] = named_workflow(
        module=helper_module,
        function="constant",
        outputs={"value": {"select": "index", "index": 1}},
        port="value",
    )
    workflow["nodes"].pop(0)
    workflow["edges"].pop(0)
    expected: int = 10
    assert (
        execute(file_name=write_workflow(tmp_path=tmp_path, workflow=workflow))
        == expected
    )


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(
            ("dictionary", {"select": "index", "index": 0}, TypeError),
            id="index-not-key",
        ),
        pytest.param(("pair", {"select": "name"}, TypeError), id="name-not-index"),
        pytest.param(
            ("pair", {"select": "index", "index": 2}, IndexError), id="index-bounds"
        ),
        pytest.param(("dictionary", {"select": "name"}, KeyError), id="missing-key"),
    ],
)
def test_selector_runtime_errors(execute_named, helper_module, tmp_path, case):
    backend, execute = execute_named
    function, selector, error = case
    workflow: dict[str, Any] = named_workflow(
        module=helper_module,
        function=function,
        outputs={"absent": selector},
        port="absent",
    )
    expected_error: Any = RuntimeError if backend == "jobflow" else error
    with pytest.raises(expected_error):
        execute(file_name=write_workflow(tmp_path=tmp_path, workflow=workflow))


@pytest.mark.parametrize("backend", ["purepython", "executorlib"])
def test_real_port_model_name_selection(helper_module, tmp_path, backend):
    pytest.importorskip(
        "aiida.engine.processes.port_model",
        reason="Installed aiida-core predates the PortModel API; current aiida-core is optional",
    )
    workflow: dict[str, Any] = named_workflow(
        module=helper_module,
        function="port_model",
        outputs={"value": {"select": "name"}},
        port="value",
    )
    path: Path = write_workflow(tmp_path=tmp_path, workflow=workflow)
    expected: int = 20
    if backend == "purepython":
        assert purepython.load_workflow_json(file_name=path) == expected
    else:
        with SingleNodeExecutor(max_workers=1) as executor:
            assert (
                executorlib.load_workflow_json(file_name=path, exe=executor).result()
                == expected
            )


@pytest.mark.parametrize(
    "selector",
    [
        {},
        {"select": "unknown"},
        {"select": "index"},
        {"select": "index", "index": True},
        {"select": "index", "index": -1},
        {"select": "index", "index": 1.0},
        {"select": "index", "index": "0"},
        {"select": "name", "index": 0},
        {"select": "whole", "index": 0},
        {"select": "name", "key": "other"},
        {"select": "whole", "extra": 0},
        0,
        "name",
        None,
    ],
)
def test_invalid_selector_shapes(selector):
    with pytest.raises(ValidationError):
        PythonWorkflowDefinitionFunctionNode.model_validate(
            {
                "id": 1,
                "type": "function",
                "value": "module.function",
                "outputs": {"value": selector},
            }
        )


@pytest.mark.parametrize("name", ["", "__result__"])
def test_reserved_output_names(name):
    with pytest.raises(ValidationError, match="Output names"):
        PythonWorkflowDefinitionFunctionNode.model_validate(
            {
                "id": 1,
                "type": "function",
                "value": "module.function",
                "outputs": {name: {"select": "whole"}},
            }
        )


@pytest.mark.parametrize("port", [0, 1, -1, True])
def test_source_port_remains_string_or_null(port):
    with pytest.raises(ValidationError):
        PythonWorkflowDefinitionEdge(source=1, target=2, sourcePort=port)


@pytest.mark.parametrize("terminal", [False, True])
def test_undeclared_reference_rejected_before_import(execute_named, tmp_path, terminal):
    _, execute = execute_named
    workflow: dict[str, Any] = named_workflow(
        module="not_importable",
        function="function",
        outputs={"value": {"select": "whole"}},
        port="value",
    )
    workflow["edges"][-1 if terminal else 1].update(source=1, sourcePort="typo")
    with pytest.raises(ValidationError, match="no declared output 'typo'"):
        execute(file_name=write_workflow(tmp_path=tmp_path, workflow=workflow))


def test_selector_schema_round_trip(helper_module, tmp_path):
    outputs: dict[str, Any] = {
        "product": {"select": "index", "index": 0},
        "quotient": {"select": "index", "index": 1},
        "length": {"select": "name"},
        "result": {"select": "whole"},
    }
    workflow: dict[str, Any] = named_workflow(
        module=helper_module, function="pair", outputs=outputs, port="product"
    )
    model: PythonWorkflowDefinitionWorkflow = (
        PythonWorkflowDefinitionWorkflow.model_validate(workflow)
    )
    dumped: dict[str, Any] = json.loads(model.dump_json())
    assert dumped["nodes"][1]["outputs"] == outputs
    assert "outputs" not in dumped["nodes"][2]
    assert (
        PythonWorkflowDefinitionWorkflow.load_json_str(model.dump_json())
        == model.model_dump()
    )
    model.dump_json_file(file_name=tmp_path / "roundtrip.json")
    assert (
        PythonWorkflowDefinitionWorkflow.load_json_file(
            file_name=tmp_path / "roundtrip.json"
        )
        == model.model_dump()
    )


def test_legacy_node_round_trip_omits_outputs():
    data: dict[str, Any] = {"id": 1, "type": "function", "value": "module.function"}
    node: PythonWorkflowDefinitionFunctionNode = (
        PythonWorkflowDefinitionFunctionNode.model_validate(data)
    )
    assert node.model_dump() == data
    assert json.loads(node.model_dump_json()) == data


@pytest.mark.parametrize("adapter", ["aiida", "cwl", "pyiron_base", "pyiron_workflow"])
@pytest.mark.parametrize("outputs", [{}, {"value": {"select": "whole"}}])
def test_unsupported_adapter_rejects_before_side_effects(
    tmp_path, monkeypatch, adapter, outputs
):
    module: Any = import_module(f"python_workflow_definition.{adapter}")
    constructor: str = {
        "aiida": "WorkGraph",
        "cwl": "_write_function_cwl",
        "pyiron_base": "Project",
        "pyiron_workflow": "Workflow",
    }[adapter]

    def forbidden(*args, **kwargs):
        pytest.fail("Adapter created resources before checking outputs")

    monkeypatch.setattr(module, constructor, forbidden)
    workflow: dict[str, Any] = named_workflow(
        module="not_importable", function="function", outputs=outputs, port=None
    )
    file_name: str = write_workflow(tmp_path=tmp_path, workflow=workflow)
    with pytest.raises(
        ValueError, match=f"{adapter} does not support function outputs"
    ):
        if adapter == "cwl":
            module.write_workflow(
                file_name=file_name, directory_path=str(tmp_path / "must-not-exist")
            )
        else:
            module.load_workflow_json(file_name=file_name)
    assert not (tmp_path / "must-not-exist").exists()


@pytest.mark.parametrize("kind", ["index", "name", "whole"])
def test_jobflow_export_import_execution(execute_named, helper_module, tmp_path, kind):
    backend, execute = execute_named
    helpers: Any = import_module(helper_module)
    producer: Any = job(helpers.dictionary if kind == "name" else helpers.pair)(x=10)
    reference: Any = {
        "index": producer.output[1],
        "name": producer.output.value,
        "whole": producer.output,
    }[kind]
    # Terminal output references an earlier function, even with a later consumer.
    consumer: Any = job(helpers.double)(
        x=producer.output[1] if kind != "name" else reference
    )
    flow: Flow = Flow([producer, consumer], output=reference)
    path: Path = tmp_path / "export.json"
    jobflow.write_workflow_json(flow=flow, file_name=str(path))
    saved: dict[str, Any] = json.loads(path.read_text())
    selector: Any = {
        "index": {"index_1": {"select": "index", "index": 1}},
        "name": {"value": {"select": "name"}},
        "whole": {
            "index_1": {"select": "index", "index": 1},
            "result": {"select": "whole"},
        },
    }[kind]
    assert saved["nodes"][0]["outputs"] == selector
    expected: Any = {
        "index": 5,
        "name": 10,
        "whole": [20, 5] if backend == "jobflow" else (20, 5),
    }[kind]
    assert execute(file_name=str(path)) == expected


@pytest.mark.parametrize("kind", ["negative", "chained", "collision", "aggregate"])
def test_jobflow_unrepresentable_references_rejected(helper_module, tmp_path, kind):
    helpers: Any = import_module(helper_module)
    producer: Any = job(helpers.pair)(x=10)
    if kind == "negative":
        reference: Any = producer.output[-1]
        flow: Flow = Flow([producer], output=reference)
        message: str = "non-negative integers"
    elif kind == "chained":
        flow = Flow([producer], output=producer.output[0].field)
        message = "Chained jobflow"
    elif kind == "aggregate":
        flow = Flow([producer], output=[producer.output])
        message = "single jobflow OutputReference"
    else:
        consumer: Any = job(helpers.double)(x=producer.output.index_0)
        flow = Flow([producer, consumer], output=producer.output[0])
        message = "name collision"
    path: Path = tmp_path / "must-not-exist.json"
    with pytest.raises(ValueError, match=message):
        jobflow.write_workflow_json(flow=flow, file_name=str(path))
    assert not path.exists()


def test_multiple_named_outputs_and_whole(execute_named, helper_module, tmp_path):
    backend, execute = execute_named
    outputs: dict[str, Any] = {
        "product": {"select": "index", "index": 0},
        "quotient": {"select": "index", "index": 1},
        "result": {"select": "whole"},
    }
    workflow: dict[str, Any] = named_workflow(
        module=helper_module, function="pair", outputs=outputs, port="product"
    )
    workflow["nodes"][2]["value"] = "python_workflow_definition.shared.get_dict"
    workflow["edges"][1]["targetPort"] = "product"
    workflow["edges"].extend(
        [
            {
                "source": 1,
                "sourcePort": "quotient",
                "target": 2,
                "targetPort": "quotient",
            },
            {"source": 1, "sourcePort": "result", "target": 2, "targetPort": "result"},
        ]
    )
    expected: Any = {
        "product": 20,
        "quotient": 5,
        "result": [20, 5] if backend == "jobflow" else (20, 5),
    }
    assert (
        execute(file_name=write_workflow(tmp_path=tmp_path, workflow=workflow))
        == expected
    )


@pytest.mark.parametrize("aggregation", ["dictionary", "list"])
def test_jobflow_export_aggregated_inputs(
    execute_named, helper_module, tmp_path, aggregation
):
    backend, execute = execute_named
    helpers: Any = import_module(helper_module)
    producer: Any = job(helpers.pair)(x=10)
    value: Any = (
        {"left": producer.output[0], "right": producer.output[1]}
        if aggregation == "dictionary"
        else [producer.output[0], producer.output[1]]
    )
    consumer: Any = job(get_dict)(combined=value)
    flow: Flow = Flow([producer, consumer], output=consumer.output)
    path: Path = tmp_path / "aggregate.json"
    jobflow.write_workflow_json(flow=flow, file_name=str(path))
    assert execute(file_name=str(path)) == {
        "combined": {"left": 20, "right": 5} if aggregation == "dictionary" else [20, 5]
    }


@pytest.mark.parametrize("kind", ["nested", "positional", "whole-name-collision"])
def test_jobflow_export_contract_rejections(helper_module, tmp_path, kind):
    helpers: Any = import_module(helper_module)
    producer: Any = job(helpers.pair)(x=10)
    if kind == "nested":
        consumer: Any = job(get_dict)(
            value={"nested": {"too_deep": producer.output[0]}}
        )
        flow: Flow = Flow([producer, consumer])
        message: str = "Nested jobflow input references"
    elif kind == "positional":
        consumer = job(helpers.double)(producer.output[0])
        flow = Flow([producer, consumer])
        message = "keyword function arguments"
    else:
        consumer = job(helpers.double)(x=producer.output.result)
        flow = Flow([producer, consumer], output=producer.output)
        message = "name collision"
    path: Path = tmp_path / "rejected.json"
    with pytest.raises(ValueError, match=message):
        jobflow.write_workflow_json(flow=flow, file_name=str(path))
    assert not path.exists()


def test_legacy_jobflow_contract_unchanged(helper_module, tmp_path):
    workflow: dict[str, Any] = named_workflow(
        module=helper_module, function="dictionary", outputs=None, port="value"
    )
    del workflow["nodes"][1]["outputs"]
    flow: Flow = jobflow.load_workflow_json(
        file_name=write_workflow(tmp_path=tmp_path, workflow=workflow)
    )
    assert flow.output is None
    expected_jobs: int = 2
    assert len(flow.jobs) == expected_jobs


@pytest.mark.parametrize(
    "case", ["missing-node", "extra-node", "missing-edge", "extra-edge"]
)
def test_declared_jobflow_output_must_be_unambiguous(tmp_path, case):
    workflow: dict[str, Any] = named_workflow(
        module="not_importable",
        function="function",
        outputs={"value": {"select": "whole"}},
        port="value",
    )
    if case == "missing-node":
        workflow["nodes"].pop()
    elif case == "extra-node":
        workflow["nodes"].append({"id": 4, "type": "output", "name": "other"})
    elif case == "missing-edge":
        workflow["edges"].pop()
    else:
        workflow["edges"].append(dict(workflow["edges"][-1]))
    with pytest.raises(
        ValueError, match="exactly one output node with one incoming edge"
    ):
        jobflow.load_workflow_json(
            file_name=write_workflow(tmp_path=tmp_path, workflow=workflow)
        )
