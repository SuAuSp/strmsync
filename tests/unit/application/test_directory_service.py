"""Safe directory use-case tests."""

from pathlib import Path

import pytest

from strmsync.application.exceptions import ConfirmationRequiredError
from strmsync.infrastructure.filesystem import DirectoryScope, PathStatus
from tests.unit.application.helpers import make_directory_service


def test_browse_only_returns_directories(tmp_path: Path) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    source.mkdir()
    destination.mkdir()
    (source / "folder").mkdir()
    (source / "file.mp4").write_bytes(b"video")
    service = make_directory_service(source, destination)

    entries = service.browse(DirectoryScope.SOURCE, source)

    assert [entry.name for entry in entries] == ["folder"]


def test_destination_creation_requires_confirmation(tmp_path: Path) -> None:
    source = tmp_path / "source"
    destination_root = tmp_path / "destination"
    missing = destination_root / "show" / "season"
    source.mkdir()
    destination_root.mkdir()
    service = make_directory_service(source, destination_root)

    assert service.validate_destination(missing).status is PathStatus.CREATABLE
    with pytest.raises(ConfirmationRequiredError):
        service.create_destination(missing, confirmed=False)
    assert not missing.exists()

    result = service.create_destination(missing, confirmed=True)
    assert result.created
    assert missing.is_dir()
