"""Archive temp files: one per request, and the sweep that bounds the strays
a killed request leaves behind (`app/services/archive_tmp.py`)."""
import os
import shutil
import stat
import time

from app import config
from app.services import archive_tmp


def _age(path, seconds):
    then = time.time() - seconds
    os.utime(path, (then, then))


def test_each_call_creates_its_own_private_file():
    a = archive_tmp.new_tmp_zip("shelf_archive_")
    b = archive_tmp.new_tmp_zip("shelf_archive_")
    assert a != b
    for p in (a, b):
        assert p.is_file()
        assert p.parent == config.DATA_DIR
        assert p.name.startswith("shelf_archive_") and p.name.endswith(".zip")
        assert stat.S_IMODE(p.stat().st_mode) == 0o600


def test_new_tmp_zip_creates_a_missing_data_dir():
    shutil.rmtree(config.DATA_DIR)
    p = archive_tmp.new_tmp_zip("shelf_import_")
    assert p.is_file() and p.parent == config.DATA_DIR


def test_sweep_removes_only_old_prefixed_top_level_zips():
    d = config.DATA_DIR
    d.mkdir(parents=True, exist_ok=True)
    (d / "import_staging").mkdir(exist_ok=True)
    old = archive_tmp.STRAY_MAX_AGE_SECONDS + 60
    gone = ["shelf_archive_x.zip", "shelf_import_y.zip", "shelf_import_tmp.zip"]
    kept_old = ["other.zip", "shelf.db", "import_staging/shelf_import_q.zip"]
    for name in gone + kept_old:
        (d / name).write_bytes(b"x")
        _age(d / name, old)
    (d / "shelf_archive_z.zip").write_bytes(b"x")  # fresh

    archive_tmp.sweep_stray()

    for name in gone:
        assert not (d / name).exists(), name
    for name in kept_old + ["shelf_archive_z.zip"]:
        assert (d / name).exists(), name


def test_sweep_on_a_missing_data_dir_is_a_no_op():
    shutil.rmtree(config.DATA_DIR, ignore_errors=True)
    archive_tmp.sweep_stray()
