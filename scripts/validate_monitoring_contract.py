"""Offline development gate for the monitoring contract, schemas and examples."""

import argparse
import json
import re
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker
from openapi_spec_validator import OpenAPIV31SpecValidator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

CONTRACT = Path(__file__).resolve().parents[1] / "docs/v2-monitoring-openapi.json"
BASE = "urn:autofix:monitoring-contract"
METHODS = {"get", "post", "put", "patch", "delete", "head", "options", "trace"}


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def walk(value):
    if isinstance(value, dict):
        yield value
        for item in value.values():
            yield from walk(item)
    elif isinstance(value, list):
        for item in value:
            yield from walk(item)


def resolve(document, value):
    while isinstance(value, dict) and "$ref" in value:
        reference = value["$ref"]
        if not reference.startswith("#/"):
            raise ValueError("Contract references must be local; validation never fetches URLs")
        value = document
        for part in reference[2:].split("/"):
            value = value[part.replace("~1", "/").replace("~0", "~")]
    return value


def validator(document, schema):
    registry = Registry().with_resource(
        BASE, Resource.from_contents(document, default_specification=DRAFT202012)
    )

    def absolute(value):
        if isinstance(value, dict):
            return {
                key: BASE + item if key == "$ref" else absolute(item) for key, item in value.items()
            }
        if isinstance(value, list):
            return [absolute(item) for item in value]
        return value

    return Draft202012Validator(absolute(schema), registry=registry, format_checker=FormatChecker())


def validate(path=CONTRACT):
    document = json.loads(path.read_text(), object_pairs_hook=unique_object)
    references = [item for item in walk(document) if "$ref" in item]
    for item in references:
        resolve(document, item)
    OpenAPIV31SpecValidator(document).validate()
    operations = []
    for path_name, item in document["paths"].items():
        for method, operation in item.items():
            if method not in METHODS:
                continue
            operations.append(operation["operationId"])
            parameters = [
                resolve(document, parameter)
                for parameter in item.get("parameters", []) + operation.get("parameters", [])
            ]
            actual = {p["name"] for p in parameters if p["in"] == "path" and p["required"]}
            if actual != set(re.findall(r"\{([^}]+)\}", path_name)):
                raise ValueError(f"Incorrect path parameters: {method} {path_name}")
            if operation["operationId"] in {
                "start_job",
                "set_pipeline_switch",
                "cancel_job",
                "replay_candidate",
                "reset_attempt_budget",
                "acknowledge_job",
                "hold_automation",
                "set_default_model",
                "set_execution_limits",
            }:
                if not any(p["name"] == "Idempotency-Key" and p["required"] for p in parameters):
                    raise ValueError("Control operations require an idempotency key")
                if operation["security"] != [{"browser_session": [], "csrf_header": []}]:
                    raise ValueError("Controls require session AND CSRF credentials")
    if len(set(operations)) != len(operations) or len(operations) != 28:
        raise ValueError("Expected 28 uniquely identified monitoring operations")
    examples = 0
    for schema in document["components"]["schemas"].values():
        Draft202012Validator.check_schema(schema)
        for example in schema.get("examples", []):
            validator(document, schema).validate(example)
            examples += 1
    for item in walk(document):
        if "schema" not in item:
            continue
        schema = item["schema"]
        Draft202012Validator.check_schema(schema)
        values = [item["example"]] if "example" in item else []
        values += [
            resolve(document, example)["value"] for example in item.get("examples", {}).values()
        ]
        for example in values:
            validator(document, schema).validate(example)
            examples += 1
    return len(operations), len(references), examples


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--path", type=Path, default=CONTRACT)
    counts = validate(parser.parse_args().path)
    print(
        f"Valid monitoring contract: {counts[0]} operations, "
        f"{counts[1]} references, {counts[2]} examples"
    )
