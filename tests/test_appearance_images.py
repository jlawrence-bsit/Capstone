"""The uploaded logo and login background on every device. The database is replaced here: nothing is read or saved in it."""
from contextlib import contextmanager

import pytest

from clients import app  # noqa: F401
from services.shared import appearance_images as images

PATH = "uploads/system-logos/" + "a" * 32 + ".png"
PNG = b"\x89PNG\r\n\x1a\nlogo"


class Rows:
    def __init__(self, value):
        self.value = value

    def scalar(self):
        return self.value


class Database:
    """Answers the statements of appearance_images: stored is {(kind, path): body}."""
    def __init__(self, ready=True, stored=()):
        self.ready, self.stored, self.asked = ready, dict(stored), 0

    @contextmanager
    def begin(self):
        self.asked += 1
        yield self

    def execute(self, statement, values=None):
        sql = str(statement)
        if "to_regclass" in sql:
            return Rows("appearance_images" if self.ready else None)
        key = (values["kind"], values["path"])
        if "INSERT INTO" in sql:
            self.stored[key] = values["body"]
            return Rows(None)
        if "NOT EXISTS" in sql:
            return Rows(None if key in self.stored else 1)
        return Rows(self.stored.get(key))


@pytest.fixture
def device(app, tmp_path, monkeypatch):  # noqa: F811
    """A computer with an empty static folder: use(database) connects it."""
    monkeypatch.setattr(images, "_checked", {})
    monkeypatch.setattr(app, "static_folder", str(tmp_path))
    with app.app_context():
        def use(database):
            monkeypatch.setattr(images, "db", type("Db", (), {"engine": database}))
            return tmp_path
        yield use


def test_an_image_uploaded_on_another_device_is_fetched_once(device):
    database = Database(stored={("logo", PATH): PNG})
    static = device(database)
    assert images.shown("logo", PATH) == PATH and (static / PATH).read_bytes() == PNG
    assert images.shown("logo", PATH) == PATH and database.asked == 1
    assert [p.name for p in (static / PATH).parent.iterdir()] == ["a" * 32 + ".png"]  # no partial file left


def test_an_image_only_this_device_has_is_shared(device):
    database = Database()
    file = device(database) / PATH
    file.parent.mkdir(parents=True)
    file.write_bytes(PNG)
    assert images.shown("logo", PATH) == PATH and database.stored == {("logo", PATH): PNG}


@pytest.mark.parametrize("ready", [True, False])
def test_an_image_found_nowhere_gives_the_default_one(device, ready):
    device(Database(ready=ready))
    assert images.shown("logo", PATH) is None and images.shown("logo", None) is None


def test_only_a_generated_name_is_ever_written(device):
    odd = "uploads/system-logos/../../app.py"
    database = Database(stored={("logo", odd): PNG})
    device(database)
    assert images.shown("logo", odd) is None and images.shown("background", PATH) is None and database.asked == 0


def test_a_database_problem_never_stops_the_page(device):
    class Broken:
        def begin(self):
            raise RuntimeError("no connection")
    device(Broken())
    assert images.shown("logo", PATH) is None
