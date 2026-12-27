"""The retrieval guide and the schema text that a view of the graph shows."""

from importlib.resources import files

from agrag.common.data_models.graph_schema import EntityType, RelationType
from agrag.evidence.view import EvidenceView


# Outside the MCP skills folder, which the full profile serves as its own skills.
_GUIDE = "retrieval_skills/agrag-retrieval/SKILL.md"


def started_text(view: EvidenceView) -> str:
    """Return the guide with the schema of the graph that a view shows.

    The guide is the packaged retrieval skill without its frontmatter. A host that
    puts the guide into the context of a model before the first call uses this text.
    The MCP retrieval tool ``agrag_get_started`` returns the same text.
    """
    skill = files("agrag.evidence").joinpath(_GUIDE).read_text(encoding="utf-8")
    _, _, guide = skill.partition("\n---\n")
    schema = view.schema
    scope = "all documents" if view.resolved.all_documents else "the documents"
    return "\n".join(
        [
            guide.lstrip("\n"),
            f"## Active graph: {schema.name}, revision {view.revision[:8]}",
            "",
            f"Every reply covers {scope} open to you, {len(view.documents)} now. "
            "These are all types of the graph. A type can have no record that is open "
            "to you.",
            "",
            "Entity types",
            *(_entity_type(item) for item in schema.entities),
            "",
            "Relationship types, with the types of the left and right entity. Read a "
            "meaning from left to right.",
            *(_relation_type(item) for item in schema.relations),
        ]
    )


def _entity_type(item: EntityType) -> str:
    """Return the line of one entity type."""
    parents = f" (a kind of {', '.join(item.parents)})" if item.parents else ""
    fields = f" Fields: {', '.join(item.properties)}." if item.properties else ""
    return f"- {item.label}{parents}: {item.description}{fields}"


def _relation_type(item: RelationType) -> str:
    """Return the line of one relationship type with its patterns."""
    arrow = "←─→" if item.symmetric else "──→"
    patterns = ", ".join(f"{left} {arrow} {right}" for left, right in item.patterns)
    ways = " Holds both ways." if item.symmetric else ""
    return f"- {item.label}: {item.description} {patterns}.{ways}"
