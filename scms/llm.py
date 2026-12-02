"""Model access. Real runs use Claude through langchain-anthropic with structured output.
Tests and dry runs use ReplayLLM, which returns pre-recorded objects, so the graph runs without an API key."""
from __future__ import annotations
import os
from typing import Callable, Type
from pydantic import BaseModel


class StructuredLLM:
    """invoke(prompt, schema) -> instance of schema"""

    def invoke(self, prompt: str, schema: Type[BaseModel], role: str) -> BaseModel:  # pragma: no cover
        raise NotImplementedError


class ClaudeLLM(StructuredLLM):
    def __init__(self, cfg: dict):
        from langchain_anthropic import ChatAnthropic
        if not os.environ.get("ANTHROPIC_API_KEY"):
            raise RuntimeError("Set the ANTHROPIC_API_KEY environment variable to run the model steps "
                               "(or use --dry-run to test the pipeline without a model).")
        c = cfg["llm"]
        self.models = {role: ChatAnthropic(model=c[f"{role}_model"], max_tokens=c["max_tokens"], temperature=c["temperature"])
                       for role in ("extract", "verify", "map")}

    def invoke(self, prompt, schema, role):
        return self.models[role].with_structured_output(schema).invoke(prompt)


class ReplayLLM(StructuredLLM):
    """Returns objects produced by a function (role, schema, prompt) -> BaseModel | dict."""

    def __init__(self, fn: Callable):
        self.fn = fn
        self.calls = []

    def invoke(self, prompt, schema, role):
        self.calls.append(role)
        out = self.fn(role, schema, prompt)
        return out if isinstance(out, BaseModel) else schema.model_validate(out)


def get_llm(cfg: dict) -> StructuredLLM:
    if cfg["llm"]["provider"] == "anthropic":
        return ClaudeLLM(cfg)
    raise ValueError(f"unknown provider {cfg['llm']['provider']}")
