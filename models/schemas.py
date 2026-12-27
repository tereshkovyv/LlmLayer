from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator

Status = Literal["contradiction", "no_contradiction", "insufficient_information"]

class StrictObject(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)

class Evidence(StrictObject):
    base_law_article: str = Field(min_length=1)
    base_law_fragment: str = Field(min_length=1)
    new_law_fragment: str = Field(min_length=1)
    explanation: str = Field(min_length=1)

class AnalysisResult(StrictObject):
    status: Status
    contradictions: list[Evidence]
    conclusion: str = Field(min_length=1)
    contradiction_count: int = Field(ge=0)
    needs_more_context: bool
    missing_information: str | None = Field(min_length=1)

    @model_validator(mode="after")
    def consistent(self):
        if (self.status == "contradiction") != bool(self.contradictions):
            raise ValueError("Статус и список противоречий не согласованы.")
        if self.contradiction_count != len(self.contradictions):
            raise ValueError("contradiction_count должен совпадать с длиной contradictions.")
        if self.needs_more_context != (self.status == "insufficient_information"):
            raise ValueError("needs_more_context должен соответствовать статусу insufficient_information.")
        if (self.missing_information is not None) != self.needs_more_context:
            raise ValueError("missing_information должен быть заполнен только при needs_more_context=true; иначе null.")
        return self

class Candidate(StrictObject):
    article: str = Field(min_length=1)
    fragment: str = Field(min_length=1)
    reason: str = Field(min_length=1)

class Extraction(StrictObject):
    new_norms: list[str]
    candidates: list[Candidate]
    uncertainties: list[str]

