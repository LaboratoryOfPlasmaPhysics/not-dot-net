"""Files attached to a page: NDN_DATA_DIR/page_files/<page id>/<name>.

No table: the folder is the list. Stored by page id so a slug rename keeps
the files; linked by slug (/pages/<slug>/files/<name>) so links read well.
"""

import os
import shutil
from pathlib import Path
from urllib.parse import quote

_FORBIDDEN = set('/\\\0')


def _root() -> Path:
    # Read at call time, not import time: tests and the deployment set it per process.
    return Path(os.environ.get("NDN_DATA_DIR", "data")) / "page_files"


def page_file_url(slug: str, name: str) -> str:
    return f"/pages/{slug}/files/{quote(name)}"


def page_files_prefix(slug: str) -> str:
    return f"/pages/{slug}/files/"


def page_file_path(page_id, name: str) -> Path:
    """Raise ValueError for a name that could leave the page's folder."""
    if not isinstance(name, str) or name in ("", ".", "..") or _FORBIDDEN & set(name) or len(name) > 200:
        raise ValueError(f"Invalid file name: {name!r}")
    return _root() / str(page_id) / name


def save_page_file(page_id, name: str, content: bytes) -> None:
    path = page_file_path(page_id, name)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    tmp.write_bytes(content)
    tmp.replace(path)


def delete_page_files(page_id) -> None:
    shutil.rmtree(_root() / str(page_id), ignore_errors=True)


def page_file_count(page_id) -> int:
    folder = _root() / str(page_id)
    return sum(1 for f in folder.iterdir() if f.is_file()) if folder.is_dir() else 0


def list_page_files(page_id) -> list[tuple[str, int]]:
    """(name, size in bytes) of each file, by name."""
    folder = _root() / str(page_id)
    if not folder.is_dir():
        return []
    return sorted((f.name, f.stat().st_size) for f in folder.iterdir() if f.is_file())


def delete_page_file(page_id, name: str) -> None:
    page_file_path(page_id, name).unlink(missing_ok=True)
