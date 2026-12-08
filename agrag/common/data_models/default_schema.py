"""The default schema: fourteen entity types and twenty-one typed relations."""

from agrag.common.data_models.graph_schema import (
    EntityType,
    GraphSchema,
    RelationType,
)


_ACTORS = ("Person", "Organization")
_THINGS = ("Object", "Software", "Work", "Dataset", "Project")
_CAUSE_SOURCES = (
    "Person",
    "Organization",
    "Event",
    "Object",
    "Software",
    "Project",
    "Organism",
    "Substance",
    "Condition",
    "Method",
    "Concept",
)


def _cross(sources: tuple[str, ...], targets: tuple[str, ...]) -> list[tuple[str, str]]:
    """Return every ordered pair from a source group and a target group."""
    return [(source, target) for source in sources for target in targets]


def _same(*labels: str) -> list[tuple[str, str]]:
    """Return a pair of each label with itself."""
    return [(label, label) for label in labels]


DEFAULT_SCHEMA = GraphSchema(
    name="default",
    version="2",
    entities=[
        EntityType(
            label="Person",
            description=(
                "A person, real or fictional, including gods and legendary people."
            ),
        ),
        EntityType(
            label="Organization",
            description=(
                "A company, institution, government, army, family or other group "
                "of people."
            ),
        ),
        EntityType(
            label="Location",
            description="A place, such as a country, town, building, room or river.",
        ),
        EntityType(
            label="Event",
            description=(
                "A happening at a certain time, such as a meeting, war, journey or "
                "accident."
            ),
        ),
        EntityType(
            label="Object",
            description=(
                "A physical thing or product, such as a tool, vehicle or device. "
                "Not a service or a job."
            ),
        ),
        EntityType(
            label="Software",
            description="A program, app, library, API or online service.",
        ),
        EntityType(
            label="Work",
            description=(
                "A written or creative work, such as a book, report, policy, song "
                "or painting."
            ),
        ),
        EntityType(label="Dataset", description="A structured body of data."),
        EntityType(label="Project", description="A planned effort to reach a goal."),
        EntityType(
            label="Organism",
            description=("An animal, plant, microbe or creature that is not a person."),
        ),
        EntityType(
            label="Substance",
            description="A material, chemical, food, drink or drug.",
        ),
        EntityType(
            label="Condition",
            description="A disease, injury, symptom or state of health.",
        ),
        EntityType(
            label="Method",
            description=(
                "A way of doing something, such as a technique, treatment, test "
                "or process."
            ),
        ),
        EntityType(
            label="Concept",
            description=(
                "A specific named term, such as a field, theory, belief, rule, "
                "service or body part. Not a feeling, a quality or a generic word."
            ),
        ),
    ],
    relations=[
        RelationType(
            label="FAMILY_OF",
            description="The two people are related by blood, marriage or adoption.",
            patterns=[("Person", "Person")],
            symmetric=True,
        ),
        RelationType(
            label="KNOWS",
            description=(
                "The two people are friends, lovers or colleagues, or meet, talk "
                "or write to each other."
            ),
            patterns=[("Person", "Person")],
            symmetric=True,
        ),
        RelationType(
            label="WORKS_FOR",
            description="The source is employed by, serves or is taught by the target.",
            patterns=[("Person", target) for target in _ACTORS],
        ),
        RelationType(
            label="BELONGS_TO",
            description="The source is a member of the target group.",
            patterns=[("Person", "Organization")],
        ),
        RelationType(
            label="LEADS",
            description="The source rules, manages or commands the target.",
            patterns=_cross(
                _ACTORS, ("Person", "Organization", "Location", "Event", "Project")
            ),
        ),
        RelationType(
            label="LIVES_IN",
            description="The source lives, was born or grew up in the target place.",
            patterns=[(source, "Location") for source in ("Person", "Organism")],
        ),
        RelationType(
            label="LOCATED_IN",
            description="The source is in, at or near the target place.",
            patterns=[
                (source, "Location")
                for source in (
                    "Organization",
                    "Location",
                    "Event",
                    "Object",
                    "Work",
                    "Project",
                    "Organism",
                    "Substance",
                )
            ],
        ),
        RelationType(
            label="PART_OF",
            description="The source is a part of the target.",
            patterns=_same(
                "Organization",
                "Event",
                "Object",
                "Software",
                "Work",
                "Dataset",
                "Project",
                "Organism",
                "Substance",
                "Condition",
                "Method",
                "Concept",
            ),
        ),
        RelationType(
            label="TYPE_OF",
            description="The source is a kind of the target.",
            patterns=_same(
                "Organization",
                "Location",
                "Event",
                "Object",
                "Software",
                "Work",
                "Organism",
                "Substance",
                "Condition",
                "Method",
                "Concept",
            ),
        ),
        RelationType(
            label="PARTICIPATED_IN",
            description="The source took part in the target.",
            patterns=_cross(
                ("Person", "Organization", "Organism", "Object"),
                ("Event", "Project"),
            ),
        ),
        RelationType(
            label="FOLLOWS",
            description="The source comes after the target in time or order.",
            patterns=[
                *_same("Event", "Work", "Method", "Person"),
                ("Event", "Condition"),
            ],
        ),
        RelationType(
            label="CREATED",
            description=(
                "The source made, wrote, built, founded or discovered the target."
            ),
            patterns=[
                *_cross(
                    _ACTORS,
                    (
                        *_THINGS,
                        "Organization",
                        "Location",
                        "Event",
                        "Substance",
                        "Method",
                        "Concept",
                    ),
                ),
                ("Organism", "Object"),
                ("Organism", "Substance"),
            ],
        ),
        RelationType(
            label="OWNS",
            description="The source owns, carries or keeps the target.",
            patterns=_cross(
                _ACTORS,
                (*_THINGS, "Organization", "Location", "Organism", "Substance"),
            ),
        ),
        RelationType(
            label="USES",
            description=(
                "The source uses, wears, eats, practices or follows the target."
            ),
            patterns=_cross(
                (*_ACTORS, "Organism", "Object", "Software", "Project", "Method"),
                (
                    "Object",
                    "Software",
                    "Work",
                    "Dataset",
                    "Organism",
                    "Substance",
                    "Method",
                    "Concept",
                ),
            ),
        ),
        RelationType(
            label="USED_FOR",
            description="The source is meant for, treats or tests the target.",
            patterns=_cross(
                ("Object", "Software", "Dataset", "Organism", "Substance", "Method"),
                (
                    "Event",
                    "Project",
                    "Condition",
                    "Method",
                    "Concept",
                    "Object",
                    "Substance",
                    "Person",
                ),
            ),
        ),
        RelationType(
            label="DEPENDS_ON",
            description="The source needs the target in order to work.",
            patterns=_cross(
                ("Software", "Project"), ("Software", "Dataset", "Project")
            ),
        ),
        RelationType(
            label="SUPPLIES",
            description="The source provides or sells the target.",
            patterns=_cross(_ACTORS, ("Object", "Software", "Dataset", "Substance")),
        ),
        RelationType(
            label="MADE_OF",
            description="The source is made of or contains the target.",
            patterns=_cross(
                ("Object", "Location", "Substance", "Organism"),
                ("Substance", "Object", "Organism"),
            ),
        ),
        RelationType(
            label="CAUSES",
            description="The source brings about the target.",
            patterns=_cross(_CAUSE_SOURCES, ("Event", "Condition")),
        ),
        RelationType(
            label="AFFECTS",
            description=(
                "The source infects, injures, harms or directly changes the target."
            ),
            patterns=_cross(
                _CAUSE_SOURCES,
                (
                    "Person",
                    "Organization",
                    "Location",
                    "Organism",
                    "Object",
                    "Condition",
                ),
            ),
        ),
        RelationType(
            label="ABOUT",
            description="The source describes or discusses the target.",
            patterns=_cross(
                ("Work", "Dataset", "Project"),
                (
                    "Person",
                    "Organization",
                    "Location",
                    "Event",
                    "Object",
                    "Software",
                    "Work",
                    "Project",
                    "Organism",
                    "Substance",
                    "Condition",
                    "Method",
                    "Concept",
                ),
            ),
        ),
    ],
)
