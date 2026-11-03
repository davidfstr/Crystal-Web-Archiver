from collections.abc import Iterator
from contextlib import contextmanager
import crystal.task
from crystal.tests.util.tasks import scheduler_thread_context
import socket
from typing import NoReturn, TYPE_CHECKING
from unittest.mock import patch

if TYPE_CHECKING:
    from crystal.task import DownloadResourceGroupTask


@contextmanager
def delay_between_downloads_minimized() -> Iterator[None]:
    old_base = crystal.task.DELAY_BETWEEN_DOWNLOADS
    old_jitter = crystal.task.DELAY_BETWEEN_DOWNLOADS_JITTER
    crystal.task.DELAY_BETWEEN_DOWNLOADS = 0
    crystal.task.DELAY_BETWEEN_DOWNLOADS_JITTER = 0
    try:
        yield
    finally:
        crystal.task.DELAY_BETWEEN_DOWNLOADS = old_base
        crystal.task.DELAY_BETWEEN_DOWNLOADS_JITTER = old_jitter


def load_children_of_drg_task(
        drg_task: 'DownloadResourceGroupTask',
        *, scheduler_thread_enabled: bool=True,
        task_added_to_project: bool=True,
        ) -> None:
    if not (scheduler_thread_enabled == False or
            task_added_to_project == False):
        raise ValueError(
            'The specified task must not be scheduled on a '
            'running scheduler thread')
    
    # Precondition
    assert not drg_task._download_members_task._children_loaded
    
    with scheduler_thread_context():
        task_unit = drg_task._download_members_task.try_get_next_task_unit()
        assert task_unit is not None
        task_unit()
    
    # Postcondition
    assert drg_task._download_members_task._children_loaded


@contextmanager
def network_down() -> Iterator[None]:
    def mock_http_resource_request__call__(self) -> NoReturn:
        raise socket.gaierror(8, 'nodename nor servname provided, or not known')
    
    with patch('crystal.download.HttpResourceRequest.__call__', mock_http_resource_request__call__):
        yield
