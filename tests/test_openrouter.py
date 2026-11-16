import sys
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from factgenie.models import ModelFactory
from factgenie.prompting.model_apis import OpenRouterAPI


def _mock_litellm(validate_response):
    return SimpleNamespace(validate_environment=MagicMock(return_value=validate_response))


def test_openrouter_provider_is_registered():
    assert "openrouter" in ModelFactory.get_model_apis()


def test_openrouter_provider_prefixes_model_name():
    mock_litellm = _mock_litellm({"keys_in_environment": True, "missing_keys": []})

    with patch.dict(sys.modules, {"litellm": mock_litellm}):
        api = OpenRouterAPI({"model": "google/gemini-2.0-flash-001"})

    assert api.get_model_service_name() == "openrouter/google/gemini-2.0-flash-001"
    mock_litellm.validate_environment.assert_called_once_with(model="openrouter/google/gemini-2.0-flash-001")


def test_openrouter_provider_requires_expected_environment_key():
    mock_litellm = _mock_litellm({"keys_in_environment": False, "missing_keys": ["OPENROUTER_API_KEY"]})

    with patch.dict(sys.modules, {"litellm": mock_litellm}):
        with pytest.raises(ValueError, match="OPENROUTER_API_KEY"):
            OpenRouterAPI({"model": "google/gemini-2.0-flash-001"})
