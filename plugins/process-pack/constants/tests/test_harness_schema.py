"""Schema tests for .process/harness.json (constants/schemas/harness.schema.json)."""
import copy
import json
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


if __name__ == "__main__":
    test_example_harness_validates()
    print("[PASS] harness.example.json matches harness.schema.json")
