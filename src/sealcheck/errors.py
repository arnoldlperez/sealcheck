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


class StationError(SealCheckError):
    """A station action that the batch's current state does not allow (C7, I2, I5)."""


class AuthorizationError(SealCheckError):
    """The acting user's role may not take this action (NFR-04, NFR-21)."""


class GateRefusedError(SealCheckError):
    """Dispatch refused by the CP3 gate. `unmet` lists every condition that failed."""

    def __init__(self, unmet: list[str]) -> None:
        self.unmet = tuple(unmet)
        super().__init__("dispatch refused: " + "; ".join(unmet))
