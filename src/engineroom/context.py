import uuid
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Context:
    """
    Who is asking, and where. Made for every call by trusted code: the actor has signed in,
    and is known to belong to the workspace.
    """

    actor: Any
    workspace: Any = None
    # Ends up in the traceback when an operation crashes.
    correlation_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    # Set by execute(), for the operation to pass on to the service.
    expected_revision: str | None = None
