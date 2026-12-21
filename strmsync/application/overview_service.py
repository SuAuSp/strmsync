"""Read-only task projections for dashboard pages."""

from strmsync.application.exceptions import TaskNotFoundError
from strmsync.application.models import TaskOverview
from strmsync.application.ports import UnitOfWorkFactory


class TaskOverviewService:
    def __init__(self, unit_of_work_factory: UnitOfWorkFactory) -> None:
        self._unit_of_work_factory = unit_of_work_factory

    def list(self) -> tuple[TaskOverview, ...]:
        with self._unit_of_work_factory() as unit_of_work:
            tasks = unit_of_work.tasks.list()
            overviews: list[TaskOverview] = []
            for task in tasks:
                targets = unit_of_work.states.get_previous_state(task.id).targets
                overviews.append(
                    TaskOverview(
                        task=task,
                        schedule=unit_of_work.schedules.get(task.id),
                        latest_run=(
                            unit_of_work.runs.list_for_task(task.id, limit=1)
                            or (None,)
                        )[0],
                        managed_target_count=len(targets),
                        managed_targets=targets,
                    )
                )
            return tuple(overviews)

    def get(self, task_id: int) -> TaskOverview:
        with self._unit_of_work_factory() as unit_of_work:
            task = unit_of_work.tasks.get(task_id)
            if task is None:
                raise TaskNotFoundError(f"task does not exist: {task_id}")
            runs = unit_of_work.runs.list_for_task(task_id, limit=1)
            targets = unit_of_work.states.get_previous_state(task_id).targets
            return TaskOverview(
                task=task,
                schedule=unit_of_work.schedules.get(task_id),
                latest_run=runs[0] if runs else None,
                managed_target_count=len(targets),
                managed_targets=targets,
            )
