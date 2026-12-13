"""Models for deterministic derived relationship rules and their proofs."""

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class DerivedFactsSettings(BaseSettings):
    """Settings for the optional derived facts rules file.

    Attributes:
        rules_file: YAML rules file path. Env: ``DERIVED_FACTS_RULES_FILE``.
    """

    model_config = SettingsConfigDict(
        env_prefix="DERIVED_FACTS_",
        env_file=".env",
        extra="ignore",
        hide_input_in_errors=True,
    )

    rules_file: Path | None = None


class RelationPremise(BaseModel):
    """A step used to prove a derived fact.

    A step is a source relationship, or a ``RESOLVED_AS`` join between two
    matched entities where two source relationships meet on different ones.

    Attributes:
        source_id: Identifier of the source entity.
        relation_type: Relationship type between the entities.
        target_id: Identifier of the target entity.
    """

    model_config = ConfigDict(frozen=True)

    source_id: str = Field(min_length=1)
    relation_type: str = Field(min_length=1)
    target_id: str = Field(min_length=1)


class DerivedRule(BaseModel):
    """A transitive or supersession rule loaded from YAML.

    Attributes:
        id: Unique, nonempty rule name.
        kind: Rule operation, either ``transitive`` or ``supersession``.
        relation: Source relationship type evaluated by the rule.
        max_hops: Maximum source-edge path length for transitive rules.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(min_length=1)
    kind: Literal["transitive", "supersession"]
    relation: str = Field(min_length=1)
    max_hops: int | None = Field(default=None, ge=1)


class DerivedFact(BaseModel):
    """A relationship inferred from source relationship premises.

    Attributes:
        source_id: Identifier of the derived relationship's source entity.
        target_id: Identifier of the derived relationship's target entity.
        relation_type: Type of the derived relationship.
        rule_id: Identifier of the rule that produced the relationship.
        premises: Ordered proof steps, including any joins between matched entities.
    """

    model_config = ConfigDict(frozen=True)

    source_id: str
    target_id: str
    relation_type: str
    rule_id: str
    premises: list[RelationPremise]


class DerivedRuleCount(BaseModel):
    """Counts of derived edges and skipped cycle entities for one rule.

    Attributes:
        rule_id: Identifier of the rule evaluated.
        edges_added: Number of derived relationships produced by the rule.
        cycles_skipped: Number of entities skipped because they belong to a
            cycle. A matched group counts once.
    """

    model_config = ConfigDict(frozen=True)

    rule_id: str
    edges_added: int = Field(ge=0)
    cycles_skipped: int = Field(ge=0)
