"""Organization ETL settings, from environment variables (.env.local). Only the URL is secret.

    ORG_MONGODB_URL       mongodb://<read-only user>:<password>@host:27017/?authSource=<db>   (required;
                          MONGODB_URL_ETL is accepted too)
    ORG_MONGODB_DB        the database name, not a host (required; MONGODB_DB_ETL is accepted too)
    ORG_REPORTS_COLLECTION the lab results collection                          (default: LIS_RESULT)
    TENANT_ID_ETL         read only this tenant's documents   (optional; ORG_TENANT_ID accepted too)
    FACILITY_ID_ETL       read only this facility's documents (optional; ORG_FACILITY_ID accepted too)
    ORG_STATUS_CODES      read only these result statuses, JSON list e.g. ["RE"]  (optional: all)
    ORG_SYNC_MINUTES      automatic sync in the app every N minutes, new / changed documents only (0 = off)
    ORG_ALLOW_PRIVILEGED_READ  true = accept a user that is not read-only (owner's choice; default false)
    ORG_SOURCE_NAME       a short name for this source, part of every import key  (default: org)
    ORG_BATCH_SIZE        documents read per batch                                 (default: 500)
    ORG_FIELD__<NAME>     where each value is in an organization document (dotted paths, see FieldMap),
                          e.g. ORG_FIELD__PATIENT_NAME=person.fullName

The field map must match the organization's documents; confirm it before the first real run
(`make org-etl ARGS="--limit 20"`, a dry run, shows only counts and error codes, never values).
"""

import re
from functools import lru_cache

from pydantic import AliasChoices, BaseModel, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.config import PROJECT_ROOT
from app.integrations.org_db import OrgSettings

DB_NAME = re.compile(r'^[^/\\. "$*<>:|?]{1,63}$')  # MongoDB database name rules


class FieldMap(BaseModel):
    """Dotted paths into one organization document. Defaults: the LIS `LIS_RESULT` collection, where one
    document is one service (e.g. CBC) of an order and a lab report is all the documents of one order."""

    group_by: str = "order_id"  # documents with the same value form one report ("" = one document per report)
    report_id: str = "order_id"
    patient_id: str = "registration_no"
    # LIS_RESULT has no patient details; these stay empty until a patient source is mapped
    patient_name: str = "patient_name"
    patient_age: str = "age"
    patient_dob: str = "dob"
    patient_gender: str = "gender"
    sample_date: str = "entered_on"  # the newest one across the order's documents
    package_name: str = "service_name"  # service names joined
    tenant: str = "tenant_id"
    facility: str = "facility_id"
    status: str = "status_code"
    updated: str = "updated_on"  # last-change time: the incremental sync re-reads documents changed since
    tests: str = "parameters"  # list of tests in one document
    # inside one test
    test_name: str = "name"
    test_value: str = "value"
    test_unit: str = "unit"
    test_range: str = "ref_range"  # text such as "12.0 - 17.0", "< 200"
    test_low: str = "ref_low"
    test_high: str = "ref_high"


class EtlConfig(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(PROJECT_ROOT / ".env", PROJECT_ROOT / ".env.local"),
        env_file_encoding="utf-8",
        env_prefix="ORG_",
        env_nested_delimiter="__",
        extra="ignore",
        populate_by_name=True,
    )

    mongodb_url: SecretStr | None = Field(
        None, validation_alias=AliasChoices("ORG_MONGODB_URL", "MONGODB_URL_ETL")
    )
    mongodb_db: str | None = Field(None, validation_alias=AliasChoices("ORG_MONGODB_DB", "MONGODB_DB_ETL"))
    reports_collection: str = "LIS_RESULT"
    tenant_id: str | None = Field(None, validation_alias=AliasChoices("ORG_TENANT_ID", "TENANT_ID_ETL"))
    facility_id: str | None = Field(None, validation_alias=AliasChoices("ORG_FACILITY_ID", "FACILITY_ID_ETL"))
    status_codes: list[str] = []
    # The owner's explicit opt-in: accept a signed-in user that is NOT read-only (e.g. an admin account).
    # The app still only reads, but the database itself would not refuse a write. Default: refused.
    allow_privileged_read: bool = False
    # Automatic sync inside the app: every N minutes import new / changed LIS documents (0 = off)
    sync_minutes: int = 0
    source_name: str = "org"
    batch_size: int = 500
    field: FieldMap = FieldMap()  # override one path with e.g. ORG_FIELD__PATIENT_NAME=person.fullName

    def has_url(self) -> bool:
        return bool(self.mongodb_url and self.mongodb_url.get_secret_value())

    def problem(self) -> str | None:
        """Why the source cannot be used (safe to print: no credentials), or None."""
        if not self.has_url():
            return "MONGODB_URL_ETL (or ORG_MONGODB_URL) is not set; a read-only user is required"
        if not self.mongodb_db:
            return "MONGODB_DB_ETL (or ORG_MONGODB_DB) is not set: the organization's database name"
        if not DB_NAME.match(self.mongodb_db):
            return (
                "MONGODB_DB_ETL is not a valid database name (it looks like a host or URL); "
                "put the database name there, e.g. lab_reports. `make mongo-etl ARGS=--check` lists them"
            )
        return None

    def configured(self) -> bool:
        return self.problem() is None

    def org_settings(self) -> OrgSettings:
        problem = self.problem()
        if problem:
            raise ValueError(problem)
        assert self.mongodb_url is not None and self.mongodb_db is not None
        return OrgSettings(
            url=self.mongodb_url.get_secret_value(),
            database=self.mongodb_db,
            collection=self.reports_collection,
            batch_size=max(1, min(self.batch_size, 5000)),
            match=self.match(),
            allow_privileged=self.allow_privileged_read,
        )

    def match(self) -> tuple[tuple[str, str | tuple[str, ...]], ...]:
        """Read filters: tenant, facility, result statuses (each only when set)."""
        out: list[tuple[str, str | tuple[str, ...]]] = []
        if self.tenant_id:
            out.append((self.field.tenant, self.tenant_id))
        if self.facility_id:
            out.append((self.field.facility, self.facility_id))
        if self.status_codes:
            out.append((self.field.status, tuple(self.status_codes)))
        return tuple(out)


@lru_cache(maxsize=1)
def get_etl_config() -> EtlConfig:
    return EtlConfig()
