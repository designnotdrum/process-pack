"""Schema tests for .process/harness.json (constants/schemas/harness.schema.json)."""
import copy
import json
import sys
from pathlib import Path

CONSTANTS = Path(__file__).resolve().parent.parent
SCHEMA = json.loads((CONSTANTS / "schemas" / "harness.schema.json").read_text())
EXAMPLE = json.loads((CONSTANTS / "examples" / "harness.example.json").read_text())


def _run_with_jsonschema():
    import jsonschema

    jsonschema.validate(EXAMPLE, SCHEMA)

    bad_level = copy.deepcopy(EXAMPLE)
    bad_level["level"] = 9
    try:
        jsonschema.validate(bad_level, SCHEMA)
        raise AssertionError("Expected ValidationError for level=9")
    except jsonschema.ValidationError:
        pass

    bad_extra = copy.deepcopy(EXAMPLE)
    bad_extra["unknown_field"] = True
    try:
        jsonschema.validate(bad_extra, SCHEMA)
        raise AssertionError("Expected ValidationError for unknown_field")
    except jsonschema.ValidationError:
        pass


def test_example_harness_validates():
    try:
        import jsonschema  # noqa: F401
    except ImportError:
        # Stdlib structural fallback when jsonschema is not installed
        for req in SCHEMA["required"]:
            assert req in EXAMPLE, f"missing required field: {req}"
        assert 0 <= EXAMPLE["level"] <= 4
        unknown = set(EXAMPLE.keys()) - set(SCHEMA["properties"].keys())
        assert not unknown, f"unexpected fields: {unknown}"
        return
    _run_with_jsonschema()


def test_slice_workers_example_passes_the_tools_own_validator():
    sys.path.insert(0, str(CONSTANTS.parent / "tools" / "slice-workers"))
    from slice_workers import validate

    block = SCHEMA["properties"]["slice_workers"]
    assert validate(EXAMPLE["slice_workers"], block, "slice_workers", SCHEMA) is None
    wrong = copy.deepcopy(EXAMPLE["slice_workers"])
    wrong["places"][0]["at_most"] = 3
    assert "unknown entry at_most" in validate(wrong, block, "slice_workers", SCHEMA)
    slice_schema = json.loads((CONSTANTS / "schemas" / "slice.schema.json").read_text())
    slice_example = json.loads((CONSTANTS / "examples" / "slice.example.json").read_text())
    assert validate(slice_example, slice_schema, "slice", slice_schema) is None


if __name__ == "__main__":
    test_example_harness_validates()
    print("[PASS] harness.example.json matches harness.schema.json")
    test_slice_workers_example_passes_the_tools_own_validator()
    print("[PASS] the slice_workers examples match their schemas, and an unknown entry doesn't")
