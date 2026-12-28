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


def test_duplicate_and_constitutional_declarations_fail_closed():
    result = validate_edit_declarations(
        (declaration("policy"), declaration("prompt"),),
        (SetPrompt(node_id="n", text="x"),),
    )
    assert not result.valid
    assert any("constitutional" in error for error in result.errors)
