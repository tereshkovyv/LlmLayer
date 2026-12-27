from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator

Status = Literal["contradiction", "no_contradiction", "insufficient_information"]

class StrictObject(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

class Evidence(StrictObject):
    base_law_article: str = Field(min_length=1)
    base_law_fragment: str = Field(min_length=1)
    new_law_fragment: str = Field(min_length=1)
    explanation: str = Field(min_length=1)

class AnalysisResult(StrictObject):
    status: Status
    contradictions: list[Evidence]
    conclusion: str = Field(min_length=1)

    @model_validator(mode="after")
    def consistent(self):
        if (self.status == "contradiction") != bool(self.contradictions):
            raise ValueError("Статус и список противоречий не согласованы.")
        return self

class Candidate(StrictObject):
    article: str = Field(min_length=1)
    fragment: str = Field(min_length=1)
    reason: str = Field(min_length=1)

class Extraction(StrictObject):
    new_norms: list[str]
    candidates: list[Candidate]
    uncertainties: list[str]

