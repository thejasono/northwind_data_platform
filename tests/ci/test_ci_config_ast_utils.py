from __future__ import annotations

import ast

from scripts.ci.lib.config_ast import extract_settings_env_catalog, stringify_message


def test_extract_settings_env_catalog_supports_string_tuple_list_and_ignores_invalid() -> None:
    src = '''
from pydantic import BaseSettings, Field

class Settings(BaseSettings):
    single: str = Field(..., env="SINGLE_ENV")
    aliases_tuple: str = Field(..., env=("ALIAS_ONE", "ALIAS_TWO"))
    aliases_list: str = Field(..., env=["LIST_ONE", "LIST_TWO"])
    mixed: str = Field(..., env=["MIXED_ONE", 123, None, "MIXED_TWO"])
    ignored: str = Field(..., env=(123, object(), False))
'''
    assert extract_settings_env_catalog(src) == {
        "SINGLE_ENV",
        "ALIAS_ONE",
        "ALIAS_TWO",
        "LIST_ONE",
        "LIST_TWO",
        "MIXED_ONE",
        "MIXED_TWO",
    }


def test_stringify_message_handles_constant_and_concatenation() -> None:
    const_node = ast.parse('"ENV is required"', mode='eval').body
    concat_node = ast.parse('"ENV" + " is required"', mode='eval').body

    assert stringify_message(const_node) == "ENV is required"
    assert stringify_message(concat_node) == "ENV is required"


def test_stringify_message_preserves_fstring_formatted_segments() -> None:
    fstring_node = ast.parse('f"ENV {var_name} must be true"', mode='eval').body

    message = stringify_message(fstring_node)
    assert message == "ENV {var_name} must be true"
