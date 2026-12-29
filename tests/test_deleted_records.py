"""What the Laboratory Custodian deletes goes to the Archive and comes back as it was (services/shared/deleted_records.py). Everything is
undone at the end of each test."""
from datetime import date, timedelta

import pytest

from database.connection import db
from database.models import (AssetMaintenance, DeletedRecord, ItAsset, Laboratory, LabStation, MaintenanceRecord,
                             MaintenanceSchedule, User)
from services.lab_custodian import asset_maintenance as maintenance
from services.shared import deleted_records
from services.shared.archive import ArchiveError
from services.lab_custodian.laboratories import pc_name

TODAY = date.today()


@pytest.fixture
def user():
    from app import app
    with app.test_request_context("/"):
        found = User.query.filter_by(position="Laboratory Custodian").first()
        if found is None or not deleted_records.ready() or ItAsset.query.count() < 2:
            pytest.skip("needs a Laboratory Custodian, two IT assets and migration 37")
        yield found
        db.session.rollback()


def _asset(at=0):
    asset = ItAsset.query.filter(ItAsset.station_id.is_(None)).order_by(ItAsset.asset_id).offset(at).first()
    AssetMaintenance.query.filter_by(asset_id=asset.asset_id).delete()
    MaintenanceRecord.query.filter_by(asset_id=asset.asset_id).delete()
    asset.condition = "Serviceable"
    db.session.flush()
    return asset


def _plan(user, name="ZZ test plan"):
    return maintenance.save_schedule(None, {"name": name, "length": "3", "unit": "months", "tasks": "Clean"}, user)[0]


def _kept(kind):
    db.session.flush()
    return DeletedRecord.query.filter_by(kind=kind).order_by(DeletedRecord.deleted_id.desc()).first()


def _record(asset, user, condition="For Repair", done=TODAY):
    maintenance.save_records([asset.asset_id], {"done_on": done.isoformat(), "performed_by": "T", "work_done": "Clean",
                                                "condition": condition, "remarks": ""}, user)
    db.session.flush()
    return MaintenanceRecord.query.filter_by(asset_id=asset.asset_id).order_by(MaintenanceRecord.record_id.desc()).first()


def test_a_deleted_record_puts_back_the_condition_and_the_due_date(user):
    asset, plan, due = _asset(), _plan(user), TODAY + timedelta(days=3)
    maintenance.assign([asset.asset_id], plan, due, user)
    db.session.flush()
    record = _record(asset, user)
    record_id, after = record.record_id, db.session.get(AssetMaintenance, asset.asset_id).next_due
    assert (asset.condition, after) == ("For Repair", maintenance.next_date(TODAY, 3))

    assert maintenance.delete_record(record, user) is True
    row = _kept("MAINTENANCE_RECORD")
    assert (asset.condition, db.session.get(AssetMaintenance, asset.asset_id).next_due) == ("Serviceable", due)

    deleted_records.restore(row, user)
    db.session.flush()
    assert db.session.get(MaintenanceRecord, record_id).work_done == "Clean"
    assert (asset.condition, db.session.get(AssetMaintenance, asset.asset_id).next_due) == ("For Repair", after)


def test_a_condition_changed_since_the_record_stays(user):
    asset = _asset()
    record = _record(asset, user)
    asset.condition = "Unserviceable"
    maintenance.delete_record(record, user)
    assert asset.condition == "Unserviceable"


def test_an_older_record_changes_nothing_on_its_item(user):
    asset = _asset()
    old = _record(asset, user, "For Repair", TODAY - timedelta(days=9))
    _record(asset, user, "For Repair")
    maintenance.delete_record(old, user)
    assert asset.condition == "For Repair"


def test_a_maintenance_comes_back_with_its_items(user):
    one, two, plan, due = _asset(), _asset(1), _plan(user), TODAY + timedelta(days=5)
    maintenance.assign([one.asset_id, two.asset_id], plan, due, user)
    db.session.flush()
    plan_id = plan.schedule_id
    assert maintenance.delete_schedule(plan, user) is True
    row = _kept("MAINTENANCE")
    assert db.session.get(AssetMaintenance, one.asset_id) is None and "2 items" in row.summary

    other = _plan(user, "ZZ TEST PLAN")  # its name is taken now
    with pytest.raises(ArchiveError):
        deleted_records.restore(row, user)
    other.name = "ZZ another"
    maintenance.assign([two.asset_id], other, due, user)
    db.session.flush()
    assert deleted_records.restore(row, user) == "1 item is on another maintenance now and stayed there."
    db.session.flush()
    item = db.session.get(AssetMaintenance, one.asset_id)
    assert (item.schedule_id, item.next_due) == (plan_id, due)
    assert db.session.get(AssetMaintenance, two.asset_id).schedule_id == other.schedule_id
    assert db.session.get(MaintenanceSchedule, plan_id).name == "ZZ test plan"


def test_a_laboratory_comes_back_with_its_pcs_and_items(user):
    from services.lab_custodian import laboratories
    asset = _asset()
    lab = Laboratory(name="ZZ test lab", room="201", station_columns=[])
    lab.stations = [LabStation(name="PC-01", position=1, details={}), LabStation(name="PC-02", position=2, details={"monitor": "As noted"})]
    db.session.add(lab)
    db.session.flush()
    asset.station, asset.station_slot = lab.stations[0], "system_unit"
    db.session.flush()
    lab_id, station_id = lab.lab_id, lab.stations[0].station_id
    assert deleted_records.keep_laboratory(lab, user) is True
    laboratories.take_asset(asset, user)
    db.session.flush()
    db.session.delete(lab)
    row = _kept("LABORATORY")
    assert db.session.get(Laboratory, lab_id) is None and row.summary == "201 · 2 PCs"
    assert row.data["headings"][0] == "PC" and asset.property_number in row.data["rows"][0]

    deleted_records.restore(row, user)
    db.session.flush()
    back = db.session.get(Laboratory, lab_id)
    assert [(s.name, s.details) for s in back.stations] == [("PC-01", {}), ("PC-02", {"monitor": "As noted"})]
    assert (asset.station_id, asset.station_slot) == (station_id, "system_unit")


def test_a_pc_is_named_once():
    assert [pc_name(name) for name in ("PC-01", "pc 4", "7")] == ["PC-01", "pc 4", "PC 7"]
