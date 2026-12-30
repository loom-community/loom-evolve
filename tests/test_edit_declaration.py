import pytest

from loom_evolve.edit_declaration import EditDeclaration, validate_edit_declarations
from loom_evolve.genotype import SetHarnessParam, SetPrompt


def declaration(component="prompt", edit_id="E1"):
    return EditDeclaration(edit_id, component, "improves retries", "retry failures")


def test_valid_declaration_matches_patch():
    result = validate_edit_declarations((declaration(),), (SetPrompt(node_id="n", text="x"),))
    assert result.valid


def test_invalid_declaration_is_rejected_without_mutating_patch():
    patch = (SetHarnessParam(key="max_steps", value=10),)
    result = validate_edit_declarations((declaration("prompt"),), patch)
    assert not result.valid
    assert patch[0].key == "max_steps"
    assert "do not match" in " ".join(result.errors)


def test_declaration_components_must_match_all_patch_components():
    declarations = (declaration("prompt"),)
    patch = (
        SetPrompt(node_id="n", text="x"),
        SetHarnessParam(key="max_steps", value=10),
    )
    result = validate_edit_declarations(declarations, patch)
    assert not result.valid
    assert "patch components exactly" in " ".join(result.errors)


def test_parse_rejects_wrong_declaration_field_types():
    from loom_evolve.edit_declaration import parse_edit_declarations

    with pytest.raises(ValueError, match="hypothesis must be a string"):
        parse_edit_declarations([{
            "edit_id": "E1",
            "component": "prompt",
            "hypothesis": ["wrong"],
            "targets_mode": "retry failures",
        }])
    with pytest.raises(ValueError, match="files must be a list of strings"):
        parse_edit_declarations([{
            "edit_id": "E1",
            "component": "prompt",
            "hypothesis": "improves retries",
            "targets_mode": "retry failures",
            "files": "single.py",
        }])


def test_duplicate_and_constitutional_declarations_fail_closed():
    result = validate_edit_declarations(
        (declaration("policy"), declaration("prompt"),),
        (SetPrompt(node_id="n", text="x"),),
    )
    assert not result.valid
    assert any("constitutional" in error for error in result.errors)
