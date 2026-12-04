"""Validation and JSON compatibility of named positional output metadata."""

import json

import pytest
from pydantic import ValidationError

from python_workflow_definition.models import (
    PythonWorkflowDefinitionFunctionNode,
    PythonWorkflowDefinitionWorkflow,
)
from python_workflow_definition.shared import reject_output_positions


@pytest.mark.parametrize(
    "positions", [None, {}, {"product": 0, "quotient": 1}, {"a": 2, "alias": 2}]
)
def test_output_positions_roundtrip(positions):
    node: PythonWorkflowDefinitionFunctionNode = PythonWorkflowDefinitionFunctionNode(
        id=1, type="function", value="module.function", outputPositions=positions
    )
    expected: dict = {"id": 1, "type": "function", "value": "module.function"}
    if positions is not None:
        expected["outputPositions"] = positions
    assert node.model_dump() == expected
    assert json.loads(node.model_dump_json()) == expected
    assert (
        PythonWorkflowDefinitionFunctionNode.model_validate_json(node.model_dump_json())
        == node
    )


@pytest.mark.parametrize(
    "positions",
    [
        pytest.param({"x": -1}, id="negative"),
        pytest.param({"x": True}, id="bool"),
        pytest.param({"x": 0.0}, id="float"),
        pytest.param({"x": "0"}, id="string-index"),
        pytest.param({"x": None}, id="null-index"),
        pytest.param({"": 0}, id="empty-name"),
        pytest.param({"__result__": 0}, id="reserved-name"),
        pytest.param({1: 0}, id="non-string-name"),
        pytest.param([], id="list"),
        pytest.param("product", id="string"),
    ],
)
def test_invalid_output_positions(positions):
    with pytest.raises(ValidationError):
        PythonWorkflowDefinitionFunctionNode.model_validate(
            {
                "id": 1,
                "type": "function",
                "value": "module.function",
                "outputPositions": positions,
            }
        )


@pytest.mark.parametrize("positions", [{}, {"product": 0}])
def test_unbound_named_reference_rejected(positions):
    with pytest.raises(ValidationError, match="quotient.*outputPositions"):
        PythonWorkflowDefinitionWorkflow.model_validate(
            {
                "version": "0.1.0",
                "nodes": [
                    {
                        "id": 1,
                        "type": "function",
                        "value": "module.function",
                        "outputPositions": positions,
                    }
                ],
                "edges": [{"source": 1, "sourcePort": "quotient", "target": 2}],
            }
        )


@pytest.mark.parametrize("port", [None, "product"])
def test_workflow_json_preserves_metadata_and_ports(port):
    data: dict = {
        "version": "0.1.0",
        "nodes": [
            {
                "id": 1,
                "type": "function",
                "value": "module.function",
                "outputPositions": {"product": 0},
            }
        ],
        "edges": [{"source": 1, "sourcePort": port, "target": 2, "targetPort": "x"}],
    }
    workflow: PythonWorkflowDefinitionWorkflow = (
        PythonWorkflowDefinitionWorkflow.model_validate(data)
    )
    assert json.loads(workflow.dump_json()) == data
    assert PythonWorkflowDefinitionWorkflow.load_json_str(workflow.dump_json()) == data


def test_reject_output_positions():
    workflow = {
        "nodes": [
            {
                "id": 1,
                "type": "function",
                "value": "module.function",
                "outputPositions": {},
            }
        ]
    }
    with pytest.raises(ValueError, match="does not support outputPositions"):
        reject_output_positions(workflow_dict=workflow, adapter="jobflow")


def test_reject_output_positions_legacy_ok():
    workflow = {"nodes": [{"id": 1, "type": "function", "value": "module.function"}]}
    reject_output_positions(workflow_dict=workflow, adapter="jobflow")
