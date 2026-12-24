"""Application-level use-case failures."""


class ApplicationError(Exception):
    """Base error suitable for CLI and future HTTP presentation layers."""


class TaskNotFoundError(ApplicationError):
    pass


class TaskAlreadyExistsError(ApplicationError):
    pass


class TaskPreparationError(ApplicationError):
    pass


class ConfirmationRequiredError(ApplicationError):
    pass


class UnsafeTaskUpdateError(ApplicationError):
    pass


class SyncExecutionError(ApplicationError):
    pass


class PasswordChangeError(ApplicationError):
    pass


class AIAssistError(ApplicationError):
    pass
