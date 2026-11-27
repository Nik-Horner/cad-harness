"""Compose the V11 native server from focused implementation modules."""
from cadai.v11.runtime import RuntimeMixin
from cadai.v11.catalog import CatalogMixin
from cadai.v11.tool_dispatch import ToolDispatchMixin
from cadai.v11.source_actions import SourceActionsMixin
from cadai.v11.native_actions import NativeActionsMixin
from cadai.v11.drawing_actions import DrawingActionsMixin
from cadai.v11.protocol import ProtocolMixin
from cadai.v11.verification import VerificationMixin
from cadai.v11.source_inventory import SourceInventoryMixin
from cadai.v11.native_checks import NativeChecksMixin
from cadai.v11.drawing_review import DrawingReviewMixin
from cadai.v11.native_operations import NativeOperationsMixin
from cadai.v11.orchestration import OrchestrationMixin


class Server(RuntimeMixin, CatalogMixin, ToolDispatchMixin, SourceActionsMixin,
             NativeActionsMixin, DrawingActionsMixin, ProtocolMixin,
             VerificationMixin, SourceInventoryMixin, NativeChecksMixin,
             DrawingReviewMixin, NativeOperationsMixin, OrchestrationMixin):
    pass
