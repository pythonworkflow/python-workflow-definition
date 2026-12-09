"""The supported executors must resolve the declared workflow output edge."""

import json
import os
import sys
from pathlib import Path

import pytest

from python_workflow_definition import executorlib, purepython

_HELPER_MODULE = "output_selection_helpers"

_HELPERS = """\
def dictionary(x: float) -> dict[str, float]:
    return {"value": x}


def double(x: float) -> float:
    return 2 * x


def pair(x):
    return x * 2, x / 2


def sequence(x):
    return [x * 2, x / 2]


def misleading_annotation(x) -> tuple:
    return {"value": x}


def constant():
    return (20, 5)


def port_model(x):
    from aiida.engine.processes.port_model import PortModel

    class Outputs(PortModel):
        value: float

    return Outputs(value=x)
"""


@pytest.fixture
def helper_module(tmp_path, monkeypatch):
    # Backend subprocesses need the same import path as this process.
    path: Path = tmp_path / f"{_HELPER_MODULE}.py"
    path.write_text(_HELPERS)
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setenv(
        "PYTHONPATH", os.pathsep.join([str(tmp_path), os.environ.get("PYTHONPATH", "")])
    )
    sys.modules.pop(_HELPER_MODULE, None)
    yield _HELPER_MODULE
    sys.modules.pop(_HELPER_MODULE, None)


@pytest.fixture(params=["purepython", "executorlib"])
def execute(request):
    if request.param == "purepython":
        yield purepython.load_workflow_json
    else:
        executor_module = pytest.importorskip("executorlib")
        with executor_module.SingleNodeExecutor(max_workers=1) as executor:
            yield lambda file_name: executorlib.load_workflow_json(
                file_name=file_name, exe=executor
            ).result()


@pytest.fixture
def workflow(helper_module) -> dict:
    return {
        "version": "0.1.0",
        "nodes": [
            {"id": 0, "type": "input", "name": "x", "value": 10.0},
            {"id": 1, "type": "function", "value": f"{helper_module}.dictionary"},
            {"id": 2, "type": "function", "value": f"{helper_module}.double"},
            {"id": 3, "type": "output", "name": "result"},
        ],
        "edges": [
            {"source": 0, "target": 1, "targetPort": "x"},
            {"source": 1, "sourcePort": "value", "target": 2, "targetPort": "x"},
            {"source": 1, "sourcePort": "value", "target": 3},
        ],
    }


def write_workflow(tmp_path: Path, workflow: dict) -> str:
    path: Path = tmp_path / "workflow.json"
    path.write_text(json.dumps(workflow))
    return str(path)


@pytest.mark.parametrize(
    ("port", "expected"),
    [
        pytest.param("value", 10.0, id="named"),
        pytest.param(None, {"value": 10.0}, id="whole"),
    ],
)
def test_declared_output_from_earlier_function(
    execute, workflow, tmp_path, port, expected
):
    workflow["edges"][-1]["sourcePort"] = port
    assert (
        execute(file_name=write_workflow(tmp_path=tmp_path, workflow=workflow))
        == expected
    )


@pytest.mark.parametrize(
    "case",
    ["no-output", "multiple-outputs", "no-output-edge", "multiple-output-edges"],
)
def test_ambiguous_workflow_output_rejected(execute, workflow, tmp_path, case):
    if case == "no-output":
        workflow["nodes"].pop()
    elif case == "multiple-outputs":
        workflow["nodes"].append({"id": 4, "type": "output", "name": "other"})
    elif case == "no-output-edge":
        workflow["edges"].pop()
    else:
        workflow["edges"].append(dict(workflow["edges"][-1]))
    workflow["nodes"][1]["value"] = "must_not_be_imported.function"
    with pytest.raises(
        ValueError, match="exactly one output node with one incoming edge"
    ):
        execute(file_name=write_workflow(tmp_path=tmp_path, workflow=workflow))
