"""Errors a tool raises on purpose, with a message written for the agent to read."""


class ToolInputError(ValueError):
    """The arguments were well-formed but cannot be answered as asked.

    The MCP server turns this into an ``is_error`` result carrying the message,
    so the model can correct itself (for example, by passing a ``port_id``).
    """


class NotFoundError(ToolInputError):
    """An ID that does not exist in the NMS."""

    def __init__(self, kind: str, entity_id: str):
        super().__init__(f"No {kind} with id {entity_id!r}.")
