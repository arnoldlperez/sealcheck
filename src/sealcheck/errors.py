"""Project exception hierarchy."""


class SealCheckError(Exception):
    """Base class for all SealCheck errors."""


class ConfigError(SealCheckError):
    """Configuration is missing or invalid."""


class IllegalTransitionError(SealCheckError):
    """A status change that the item or batch state machine does not allow (report §7.4)."""


class IntakeError(SealCheckError):
    """A recipient list was rejected at Batch Intake (C1, I1).

    `problems` lists every reason, so the sender can fix the file in one pass.
    """

    def __init__(self, problems: list[str]) -> None:
        self.problems = tuple(problems)
        super().__init__("; ".join(problems))


class EngineError(SealCheckError):
    """An extraction engine failed or timed out (C4)."""
