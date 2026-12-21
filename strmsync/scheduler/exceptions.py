"""Scheduler-specific failures."""


class SchedulerError(Exception):
    pass


class SchedulerClosedError(SchedulerError):
    pass


class ScheduleNotFoundError(SchedulerError):
    pass
