"""Shared test setup.

The agent tests replace ``ChatOpenAI`` with a deterministic fake, but
``_build_llm()`` validates ``DEEPSEEK_API_KEY`` before constructing the client.
A dummy value keeps the suite runnable from a clean checkout without network
access or a real credential.
"""

import pytest


@pytest.fixture(autouse=True)
def _dummy_llm_key(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-dummy-no-network")
