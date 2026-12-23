"""Base types shared by the API, the services and the forms (no web or database code here)."""

from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel


class CamelModel(BaseModel):
    """camelCase in JSON, snake_case in Python; unknown fields are an error in both directions."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")
