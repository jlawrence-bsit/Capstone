"""The Procurement and IT Assets & Laboratories figures of the Administrator's dashboard (services/admin/module_stats.py).
Only reads the configured database."""

from clients import app  # noqa: F401 - fixture
from services.admin import module_stats


def test_the_figures_add_up(app):
    with app.app_context():
        p, lab = module_stats.procurement(), module_stats.laboratory()
        d = p["deliveries"]
        assert d["pending"] + d["partial"] + d["delivered"] == d["total"]
        assert p["proposals"]["in_process"] + p["proposals"]["completed"] == p["proposals"]["total"]
        assert sum(lab["life"].values()) <= lab["placed"]  # serviceable life: only the PCs in a laboratory
        assert 0 <= lab["placed"] <= lab["assets"] and 0 <= lab["reminded"] <= lab["assets"]
