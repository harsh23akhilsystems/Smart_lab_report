"""Request/response models for the wizard and review APIs."""

import re
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic.alias_generators import to_camel

PROBLEMS: dict[str, str] = {
    "thyroid": "Thyroid",
    "diabetes": "Diabetes / high sugar",
    "high_cholesterol": "High cholesterol",
    "high_bp": "High BP",
    "weight_gain": "Weight gain",
    "weight_loss_goal": "Weight loss goal",
    "fatigue": "Fatigue / tiredness",
    "hair_fall": "Hair fall",
    "joint_pain": "Joint pain",
    "acidity": "Acidity / digestion",
    "fatty_liver": "Fatty liver",
    "kidney": "Kidney concern",
    "anaemia": "Anaemia",
    "vitamin_deficiency": "Vitamin deficiency",
    "pcos": "PCOS",
    "sleep": "Sleep problems",
    "stress": "Stress",
    "other": "Other",
}
_PHONE = re.compile(r"^\+?[0-9 \-]{7,16}$")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class _In(BaseModel):
    """camelCase in JSON. Unknown fields are refused, so a client cannot send a status or a flag: the rules
    engine calculates them."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, alias_generator=to_camel)


class WizardDetails(_In):
    # Step 1
    name: str = Field(min_length=1, max_length=120)
    age: int = Field(ge=1, le=120)
    gender: Literal["male", "female", "other"]
    height_cm: float = Field(ge=50, le=250)
    weight_kg: float = Field(ge=10, le=300)
    waist_cm: float | None = Field(default=None, ge=30, le=250)
    phone: str | None = Field(default=None, max_length=20)
    email: str | None = Field(default=None, max_length=200)
    diet_preference: Literal["veg", "nonveg", "eggetarian", "vegan"]
    region: str | None = Field(default=None, max_length=60)
    allergies: list[str] = Field(default_factory=list, max_length=20)
    is_pregnant: bool = False
    consent: bool
    language: Literal["en", "hi"] = "en"
    package_name: str | None = Field(default=None, max_length=100)
    # Step 2
    problems: list[str] = Field(default_factory=list, max_length=len(PROBLEMS))
    problems_other: str | None = Field(default=None, max_length=500)
    current_medicines: str | None = Field(default=None, max_length=1000)
    activity: Literal["sedentary", "light", "moderate", "active"] = "sedentary"
    # Staff/admin: the hospital the report is made for (checked against the user's hospitals).
    hospital_id: str | None = Field(default=None, max_length=32)

    @field_validator(
        "phone",
        "email",
        "region",
        "waist_cm",
        "package_name",
        "problems_other",
        "current_medicines",
        "hospital_id",
        mode="before",
    )
    @classmethod
    def _blank_none(cls, v: object) -> object:
        return None if v == "" else v

    @field_validator("phone")
    @classmethod
    def _phone(cls, v: str | None) -> str | None:
        if v and not _PHONE.match(v):
            raise ValueError("Enter a valid phone number")
        return v

    @field_validator("email")
    @classmethod
    def _email(cls, v: str | None) -> str | None:
        if v and not _EMAIL.match(v):
            raise ValueError("Enter a valid email address")
        return v

    @field_validator("allergies")
    @classmethod
    def _allergies(cls, v: list[str]) -> list[str]:
        return [a.strip()[:40] for a in v if a.strip()]

    @field_validator("problems")
    @classmethod
    def _problems(cls, v: list[str]) -> list[str]:
        bad = [p for p in v if p not in PROBLEMS]
        if bad:
            raise ValueError("contains an unknown problem")
        return sorted(set(v))

    @model_validator(mode="after")
    def _checks(self) -> "WizardDetails":
        if not self.consent:
            raise ValueError("Consent is required before uploading a report")
        if self.gender != "female":
            self.is_pregnant = False
        return self


class ResultRowIn(_In):
    id: str | None = None
    analyte_code: str | None = Field(default=None, max_length=32)
    raw_name: str = Field(min_length=1, max_length=160)
    # No NaN / Infinity: they break status, charts and the JSON snapshot.
    value: float | None = Field(default=None, allow_inf_nan=False)
    value_text: str | None = Field(default=None, max_length=40)
    unit: str | None = Field(default=None, max_length=32)
    ref_low: float | None = Field(default=None, allow_inf_nan=False)
    ref_high: float | None = Field(default=None, allow_inf_nan=False)
    sample_date: date | None = None
    is_current: bool = True
    source: Literal["pdf_text", "ocr", "ai_structured", "manual", "org_import"] = "manual"

    @field_validator("value_text", "unit", "analyte_code", mode="before")
    @classmethod
    def _blank(cls, v: object) -> object:
        return None if v == "" else v

    @field_validator("raw_name", "value_text", "unit", mode="after")
    @classmethod
    def _no_control(cls, v: str | None) -> str | None:
        if v is None:
            return v
        v = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069]", "", v)
        if not v.strip() and v is not None:
            raise ValueError("enter readable text")
        return v

    @model_validator(mode="after")
    def _check(self) -> "ResultRowIn":
        if self.value is None and not self.value_text:
            raise ValueError(f"{self.raw_name}: enter a value")
        if self.ref_low is not None and self.ref_high is not None and self.ref_low >= self.ref_high:
            raise ValueError(f"{self.raw_name}: range low must be below range high")
        if not self.is_current and self.sample_date is None:
            raise ValueError(f"{self.raw_name}: previous results need a sample date")
        return self


class ResultsIn(_In):
    rows: list[ResultRowIn] = Field(max_length=500)
