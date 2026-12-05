"""Pydantic models for an extracted product record (see docs/design.md → Schema).

Two record classes:
- ProductExtraction: what the LLM fills in. Its JSON schema is the tool's input_schema.
- ProductRecord: ProductExtraction + source_file, which is set by code, never by the LLM.

Strict tool use requires every object to have additionalProperties: false and
every property listed as required, so all models forbid extra keys and no field
has a default. "Optional" values are written as `str | None` (required, nullable).

Strict mode only guarantees the *shape*. The cross-field status rules below are
enforced by Pydantic after the response comes back.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class _StrictModel(BaseModel):
    """Base class: reject unknown keys (→ additionalProperties: false in the schema)."""

    model_config = ConfigDict(extra="forbid")


class Evidence(_StrictModel):
    quote: str = Field(description="Exact text copied verbatim from the source document.")
    page: int = Field(description="Page number from the '=== Page N ===' marker the quote appears under.")


class ExtractedField(_StrictModel):
    status: Literal["found", "not_stated", "ambiguous"] = Field(
        description=(
            "found: the document states one clear value. "
            "not_stated: the document does not mention it. "
            "ambiguous: the document supports two or more different values."
        )
    )
    value: str | None = Field(description="The value if status is 'found', otherwise null.")
    candidates: list[str] = Field(
        description="The competing values if status is 'ambiguous' (at least 2), otherwise empty."
    )
    evidence: list[Evidence] = Field(
        description="Supporting quotes. At least 1 if found or ambiguous; empty if not_stated."
    )

    @model_validator(mode="after")
    def _check_status_rules(self) -> "ExtractedField":
        n_cand, n_ev = len(self.candidates), len(self.evidence)

        if self.status == "found":
            if self.value is None:
                raise ValueError("status='found' requires a non-null value")
            if not self.value.strip():
                raise ValueError(f"status='found' requires a non-empty value (got {self.value!r})")
            if n_cand != 0:
                raise ValueError(f"status='found' requires empty candidates (got {n_cand})")
            if n_ev < 1:
                raise ValueError("status='found' requires at least 1 evidence item (got 0)")

        elif self.status == "not_stated":
            if self.value is not None:
                raise ValueError(f"status='not_stated' requires value=null (got {self.value!r})")
            if n_cand != 0:
                raise ValueError(f"status='not_stated' requires empty candidates (got {n_cand})")
            if n_ev != 0:
                raise ValueError(f"status='not_stated' requires empty evidence (got {n_ev})")

        elif self.status == "ambiguous":
            if self.value is not None:
                raise ValueError(f"status='ambiguous' requires value=null (got {self.value!r})")
            if n_cand < 2:
                raise ValueError(f"status='ambiguous' requires at least 2 candidates (got {n_cand})")
            # Compared ignoring case and surrounding spaces: "Cedar" and "cedar " are one value.
            if len({c.strip().casefold() for c in self.candidates}) != n_cand:
                raise ValueError(f"status='ambiguous' requires distinct candidates (got {self.candidates!r})")
            if n_ev < 1:
                raise ValueError("status='ambiguous' requires at least 1 evidence item (got 0)")

        return self


class MaterialComponent(_StrictModel):
    component: str = Field(description="Part of the product, e.g. 'frame', 'seat slats'.")
    material: ExtractedField


class Dimension(_StrictModel):
    name: str = Field(description="What is measured, e.g. 'length', 'seat height'.")
    value: str = Field(description="The measurement exactly as written in the source, units included.")
    evidence: Evidence


class ProductExtraction(_StrictModel):
    """Everything the LLM extracts. Used as the tool's input_schema."""

    manufacturer: ExtractedField
    product_name: ExtractedField
    model_code: ExtractedField
    product_type: ExtractedField
    intended_use: ExtractedField
    weight: ExtractedField
    materials: list[MaterialComponent]
    dimensions: list[Dimension]


class ProductRecord(ProductExtraction):
    """Final record: the extraction plus source_file, set in code."""

    source_file: str = Field(
        description="Path to the source document, relative to the repo root (e.g. data/raw/x.pdf)."
    )
