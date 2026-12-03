"""Structured outputs the models must return. Every value carries a verbatim evidence quote."""
from __future__ import annotations
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field

FIELDS = ["measured_species", "instruments_or_data_sources", "units", "data_collection_resolution",
          "averaging_period", "micro_environment", "indoor_outdoor", "country", "state_region", "city"]


class Value(BaseModel):
    model_config = ConfigDict(extra="allow")   # replay keeps evidence fingerprints alongside the value
    value: str = Field(description="The value, in the SCMS vocabulary where one fits")
    evidence: str = Field(description="A short VERBATIM quote (5-40 words) copied from the paper text that supports the value")
    section: str = Field(default="", description="Section the quote comes from: abstract, methods, results, table")
    detail: str = Field(default="", description="Optional: model number and manufacturer for instruments, or a qualifier")


class Extraction(BaseModel):
    study_type: Literal["direct measurement", "modeled/secondary data", "mixed", "methods/simulation"]
    measured_species: list[Value] = []
    instruments_or_data_sources: list[Value] = []
    units: list[Value] = []
    data_collection_resolution: list[Value] = []
    averaging_period: list[Value] = []
    micro_environment: list[Value] = []
    indoor_outdoor: list[Value] = Field(default=[], description="At most one value: Indoor, Outdoor, Indoor and outdoor")
    country: list[Value] = []
    state_region: list[Value] = []
    city: list[Value] = []


class FieldCheck(BaseModel):
    field: str
    verdict: Literal["correct", "partially_correct", "incorrect"]
    remove: list[str] = Field(default=[], description="Extracted values that are wrong")
    add: list[Value] = Field(default=[], description="Values the extractor missed, each with a verbatim quote")
    reason: str = ""


class Verification(BaseModel):
    checks: list[FieldCheck]
    notes: str = ""


class MappingChoice(BaseModel):
    term: str
    chosen_ids: list[str] = Field(default=[], description="IDs picked ONLY from the candidate list; empty if none fits")
    match_types: list[Literal["exact", "close", "broad", "narrow", "related"]] = []
    reason: str = ""


class MappingResult(BaseModel):
    choices: list[MappingChoice]
