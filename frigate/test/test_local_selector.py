"""Ensure the strict local planner honors the existing lazy chat selection."""

import unittest
from unittest.mock import MagicMock

from frigate.config import FrigateConfig, GenAIConfig, GenAIProviderEnum
from frigate.config.camera.genai import GenAIRoleEnum
from frigate.genai.manager import GenAIClientManager
from local_ai import Llama


class TestSelector(unittest.TestCase):
    def test_selection(self) -> None:
        """Reject other roles, destinations and nonlocal providers."""
        config = MagicMock(spec=FrigateConfig)
        entry = GenAIConfig(
            provider=GenAIProviderEnum.llamacpp,
            model="lab",
            api_key="k" * 32,
            base_url="http://127.0.0.1:8080",
            roles=[GenAIRoleEnum.chat],
        )
        config.genai = {"test": entry}
        manager = GenAIClientManager(config)
        self.assertEqual(manager.local_selector(), Llama("lab", "k" * 32))
        for change in (
            dict(base_url="https://example.invalid"),
            dict(api_key=None),
            dict(provider=GenAIProviderEnum.openai),
            dict(roles=[GenAIRoleEnum.descriptions]),
        ):
            config.genai = {"test": entry.model_copy(update=change)}
            manager.update_config(config)
            self.assertIsNone(manager.local_selector())
        self.assertFalse(manager._clients)
