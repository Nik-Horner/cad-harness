"""Recipe (build instructions) for native FreeCAD part files.

See docs/FEATURE_TREE.md. The part file itself is a `.FCStd`; this package
only validates the JSON recipe that creates one (`model`), evaluates
parameter expressions for initial values (`expr`) and holds the printing
defaults Proto applies (`rules`). FreeCAD-side code lives in `cadai.fc`.
"""

from .model import DocError, describe_document, describe_node, normalize_document, schema_for_prompt  # noqa: F401
