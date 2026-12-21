"""Domain-specific exceptions."""


class DomainError(Exception):
    """Base class for errors raised by the pure domain layer."""


class ConfigurationError(DomainError):
    """Raised when planner input violates the domain contract."""

    def __init__(self, errors: tuple[str, ...]) -> None:
        self.errors = errors
        super().__init__("Invalid planner input: " + "; ".join(errors))

