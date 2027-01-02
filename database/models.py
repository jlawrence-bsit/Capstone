"""SQLAlchemy models for CCSFP authentication, administration, and procurement."""

from datetime import datetime, timezone

from flask import current_app
from flask_login import UserMixin
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy import (
    CheckConstraint,
    ForeignKeyConstraint,
    FetchedValue,
    Index,
    UniqueConstraint,
    func,
    text,
)
from werkzeug.security import check_password_hash, generate_password_hash

from config import (
    ACCOUNT_STATUSES,
    STATUS_APPROVED,
    STATUS_INACTIVE,
    STATUS_PENDING,
    STATUS_REJECTED,
    STATUS_SUSPENDED,
)
from .connection import db


def utcnow():
    return datetime.now(timezone.utc)


class User(UserMixin, db.Model):
    __tablename__ = "users"

    id = db.Column("user_id", db.BigInteger, primary_key=True)
    first_name = db.Column(db.String(100), nullable=False)
    middle_name = db.Column(db.String(100))
    last_name = db.Column(db.String(100), nullable=False)
    suffix = db.Column(db.String(20))
    email = db.Column(db.String(255), nullable=False)
    account_role = db.Column(db.String(30), nullable=False, default="OPERATIONAL", server_default=text("'OPERATIONAL'"))
    username = db.Column(db.String(50))
    position = db.Column(db.String(100), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow, server_default=func.now())

    authentication_record = db.relationship("UserAuthentication", uselist=False, back_populates="user", cascade="all, delete-orphan")
    account_status_record = db.relationship("UserAccountStatus", uselist=False, back_populates="user", cascade="all, delete-orphan", foreign_keys="UserAccountStatus.user_id")
    certificates = db.relationship("UserAppointmentCertificate", back_populates="user", cascade="all, delete-orphan", foreign_keys="UserAppointmentCertificate.user_id", order_by="UserAppointmentCertificate.uploaded_at.desc()")
    otp_records = db.relationship("UserOTPRecord", back_populates="user", cascade="all, delete-orphan", order_by="UserOTPRecord.created_at.desc()")

    __table_args__ = (Index("uq_users_email_lower", func.lower(email), unique=True),)

    def _authentication(self, create=False):
        if self.authentication_record is None and create:
            self.authentication_record = UserAuthentication()
        return self.authentication_record

    def _account_status(self, create=False):
        if self.account_status_record is None and create:
            self.account_status_record = UserAccountStatus(account_status=STATUS_PENDING)
        return self.account_status_record

    def _certificate(self, create=False):
        if not self.certificates and create:
            self.certificates.append(UserAppointmentCertificate(file_path="", file_name="", verification_status="Pending"))
        return self.certificates[0] if self.certificates else None

    def _active_otp(self, create=False, purpose=None):
        """The newest unused OTP, optionally restricted to one purpose (each purpose has its own codes)."""
        record = next(
            (item for item in self.otp_records
             if item.consumed_at is None and (purpose is None or item.otp_purpose == purpose)),
            None,
        )
        if record is None and create:
            record = UserOTPRecord(otp_hash="", otp_purpose=purpose or "registration", otp_expires_at=utcnow())
            self.otp_records.insert(0, record)
        return record

    def active_otps(self):
        return [item for item in self.otp_records if item.consumed_at is None]

    @property
    def password_hash(self):
        record = self._authentication()
        return record.password_hash if record else None

    @password_hash.setter
    def password_hash(self, value):
        if value is not None:
            self._authentication(True).password_hash = value

    @property
    def password_changed_at(self):
        record = self._authentication()
        return record.password_changed_at if record else None

    @password_changed_at.setter
    def password_changed_at(self, value):
        if value is not None:
            self._authentication(True).password_changed_at = value

    @property
    def email_verified_at(self):
        record = self._authentication()
        return record.email_verified_at if record else None

    @email_verified_at.setter
    def email_verified_at(self, value):
        record = self._authentication(create=value is not None)
        if record is not None:
            record.email_verified_at = value

    @property
    def account_status(self):
        record = self._account_status()
        return record.account_status if record else STATUS_PENDING

    @account_status.setter
    def account_status(self, value):
        self._account_status(True).account_status = value

    @property
    def rejection_reason(self):
        record = self._account_status()
        return record.rejection_reason if record else None

    @rejection_reason.setter
    def rejection_reason(self, value):
        self._account_status(True).rejection_reason = value

    @property
    def approved_by(self):
        record = self._account_status()
        return record.approved_by if record else None

    @approved_by.setter
    def approved_by(self, value):
        self._account_status(True).approved_by = value

    @property
    def approved_at(self):
        record = self._account_status()
        return record.approved_at if record else None

    @approved_at.setter
    def approved_at(self, value):
        self._account_status(True).approved_at = value

    @property
    def appointment_certificate_path(self):
        record = self._certificate()
        return record.file_path if record else None

    @appointment_certificate_path.setter
    def appointment_certificate_path(self, value):
        if value is not None:
            self._certificate(True).file_path = value

    @property
    def appointment_certificate_name(self):
        record = self._certificate()
        return record.file_name if record else None

    @appointment_certificate_name.setter
    def appointment_certificate_name(self, value):
        if value is not None:
            self._certificate(True).file_name = value

    @property
    def certificate_verification_status(self):
        record = self._certificate()
        return record.verification_status if record else "Pending"

    @certificate_verification_status.setter
    def certificate_verification_status(self, value):
        if value is not None:
            self._certificate(True).verification_status = value

    @property
    def certificate_verified_by(self):
        record = self._certificate()
        return record.verified_by if record else None

    @certificate_verified_by.setter
    def certificate_verified_by(self, value):
        self._certificate(True).verified_by = value

    @property
    def certificate_verified_at(self):
        record = self._certificate()
        return record.verified_at if record else None

    @certificate_verified_at.setter
    def certificate_verified_at(self, value):
        self._certificate(True).verified_at = value

    @property
    def certificate_rejection_reason(self):
        record = self._certificate()
        return record.rejection_reason if record else None

    @certificate_rejection_reason.setter
    def certificate_rejection_reason(self, value):
        self._certificate(True).rejection_reason = value

    @property
    def otp_hash(self):
        record = self._active_otp()
        return record.otp_hash if record else None

    @otp_hash.setter
    def otp_hash(self, value):
        if value is not None:
            self._active_otp(True).otp_hash = value

    @property
    def otp_purpose(self):
        record = self._active_otp()
        return record.otp_purpose if record else None

    @otp_purpose.setter
    def otp_purpose(self, value):
        if value is not None:
            self._active_otp(True).otp_purpose = value

    @property
    def otp_expires_at(self):
        record = self._active_otp()
        return record.otp_expires_at if record else None

    @otp_expires_at.setter
    def otp_expires_at(self, value):
        if value is not None:
            self._active_otp(True).otp_expires_at = value

    @property
    def otp_attempts(self):
        record = self._active_otp()
        return record.otp_attempts if record else 0

    @otp_attempts.setter
    def otp_attempts(self, value):
        if value is not None:
            self._active_otp(True).otp_attempts = value

    @property
    def otp_last_sent_at(self):
        record = self._active_otp()
        return record.otp_last_sent_at if record else None

    @otp_last_sent_at.setter
    def otp_last_sent_at(self, value):
        if value is not None:
            self._active_otp(True).otp_last_sent_at = value

    @property
    def otp_resend_count(self):
        record = self._active_otp()
        return record.otp_resend_count if record else 0

    @otp_resend_count.setter
    def otp_resend_count(self, value):
        if value is not None:
            self._active_otp(True).otp_resend_count = value

    def set_password(self, raw_password):
        self.password_hash = generate_password_hash(raw_password)
        self.password_changed_at = utcnow()

    def check_password(self, raw_password):
        return bool(self.password_hash) and check_password_hash(self.password_hash, raw_password)

    @property
    def full_name(self):
        return " ".join(part for part in (self.first_name, self.middle_name, self.last_name, self.suffix) if part)

    @property
    def is_super_admin(self):
        return self.account_role == "SUPER_ADMINISTRATOR"

    @property
    def is_admin(self):
        """A regular Administrator (never the Super Administrator). Decided by the stored role only."""
        return self.account_role == "ADMINISTRATOR"

    @property
    def is_operational(self):
        return not self.is_admin and not self.is_super_admin

    @property
    def is_approved(self):
        return self.account_status == STATUS_APPROVED

    @property
    def is_pending(self):
        return self.account_status == STATUS_PENDING

    @property
    def is_rejected(self):
        return self.account_status == STATUS_REJECTED

    @property
    def is_inactive(self):
        return self.account_status == STATUS_INACTIVE

    @property
    def is_suspended(self):
        return self.account_status == STATUS_SUSPENDED

    @property
    def status_reason(self):
        record = self._account_status()
        return record.status_reason if record else None

    @status_reason.setter
    def status_reason(self, value):
        self._account_status(True).status_reason = value

    @property
    def has_certificate(self):
        return bool(self.appointment_certificate_path and self.appointment_certificate_name)

    def __repr__(self):
        return f"<User {self.email} ({self.account_status})>"


class UserAuthentication(db.Model):
    __tablename__ = "user_authentication"
    user_id = db.Column(db.BigInteger, db.ForeignKey("users.user_id", ondelete="CASCADE"), primary_key=True)
    password_hash = db.Column(db.String(255), nullable=False)
    email_verified_at = db.Column(db.DateTime(timezone=True))
    password_changed_at = db.Column(db.DateTime(timezone=True))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=utcnow)
    user = db.relationship("User", back_populates="authentication_record")


class UserAccountStatus(db.Model):
    __tablename__ = "user_account_status"
    user_id = db.Column(db.BigInteger, db.ForeignKey("users.user_id", ondelete="CASCADE"), primary_key=True)
    account_status = db.Column(db.String(20), nullable=False, default=STATUS_PENDING, server_default=text("'Pending'"))
    rejection_reason = db.Column(db.Text)
    status_reason = db.Column(db.Text)
    approved_by = db.Column(db.BigInteger, db.ForeignKey("users.user_id", ondelete="SET NULL"))
    approved_at = db.Column(db.DateTime(timezone=True))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=utcnow)
    user = db.relationship("User", back_populates="account_status_record", foreign_keys=[user_id])
    approver = db.relationship("User", foreign_keys=[approved_by])

    __table_args__ = (
        CheckConstraint(
            "account_status IN (" + ", ".join(f"'{value}'" for value in ACCOUNT_STATUSES) + ")",
            name="ck_user_account_status",
        ),
    )


class UserOTPRecord(db.Model):
    __tablename__ = "user_otp_records"
    otp_id = db.Column(db.BigInteger, primary_key=True)
    user_id = db.Column(db.BigInteger, db.ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False)
    otp_hash = db.Column(db.String(64), nullable=False)
    otp_purpose = db.Column(db.String(30), nullable=False)
    otp_target = db.Column(db.String(255))
    otp_expires_at = db.Column(db.DateTime(timezone=True), nullable=False)
    otp_attempts = db.Column(db.Integer, nullable=False, default=0, server_default=text("0"))
    otp_last_sent_at = db.Column(db.DateTime(timezone=True))
    otp_resend_count = db.Column(db.Integer, nullable=False, default=0, server_default=text("0"))
    consumed_at = db.Column(db.DateTime(timezone=True))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=func.now())
    user = db.relationship("User", back_populates="otp_records")


class UserAppointmentCertificate(db.Model):
    __tablename__ = "user_appointment_certificates"
    certificate_id = db.Column(db.BigInteger, primary_key=True)
    user_id = db.Column(db.BigInteger, db.ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False)
    file_path = db.Column(db.String(500), nullable=False)
    file_name = db.Column(db.String(255), nullable=False)
    verification_status = db.Column(db.String(20), nullable=False, default="Pending", server_default=text("'Pending'"))
    verified_by = db.Column(db.BigInteger, db.ForeignKey("users.user_id", ondelete="SET NULL"))
    verified_at = db.Column(db.DateTime(timezone=True))
    rejection_reason = db.Column(db.Text)
    uploaded_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=utcnow)
    user = db.relationship("User", back_populates="certificates", foreign_keys=[user_id])
    verifier = db.relationship("User", foreign_keys=[verified_by])


class AdminActivityLog(db.Model):
    __tablename__ = "admin_activity_logs"

    id = db.Column("activity_log_id", db.Integer, primary_key=True)

    administrator_id = db.Column(
        db.BigInteger,
        db.ForeignKey("users.user_id", ondelete="SET NULL")
    )

    target_user_id = db.Column(
        db.BigInteger,
        db.ForeignKey("users.user_id", ondelete="SET NULL")
    )

    action = db.Column(db.String(50), nullable=False)
    remarks = db.Column(db.Text)

    # ADMIN = administrative action, SECURITY = authentication/security event,
    # USER = other user activity, SYSTEM = maintenance and backup operations.
    category = db.Column(db.String(20), nullable=False, default="ADMIN", server_default=text("'ADMIN'"))
    ip_address = db.Column(db.String(45))

    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=utcnow,
        server_default=func.now()
    )

    administrator = db.relationship(
        "User",
        foreign_keys=[administrator_id]
    )

    target_user = db.relationship(
        "User",
        foreign_keys=[target_user_id]
    )

    __table_args__ = (
        Index("ix_admin_activity_logs_administrator_id", "administrator_id"),
        Index("ix_admin_activity_logs_target_user_id", "target_user_id"),
        Index("ix_admin_activity_logs_created_at", "created_at"),
        Index("ix_admin_activity_logs_category", "category"),
    )


class SystemColor(db.Model):
    __tablename__ = "system_color"

    id = db.Column(
        db.SmallInteger,
        primary_key=True,
        default=1
    )

    primary_color = db.Column(
        db.String(7),
        nullable=False,
        default="#1010CA",
        server_default=text("'#1010CA'")
    )

    secondary_color = db.Column(
        db.String(7),
        nullable=False,
        default="#D61616",
        server_default=text("'#D61616'")
    )

    background_image_path = db.Column(db.String(500))
    logo_image_path = db.Column(db.String(500))
    theme_mode = db.Column(db.String(10), nullable=False, default="system", server_default=text("'system'"))
    system_name = db.Column(db.String(100))
    # IT Equipment Management (Laboratory Management > Serviceable Life): years from the acquisition year, and how many
    # years before its end the Laboratory Custodian is reminded (migrations/manual/32_shelf_life_settings.sql).
    # The two columns keep the names they were made with: every computer that uses the database reads them.
    serviceable_life_years = db.Column("shelf_life_years", db.SmallInteger, nullable=False, default=5, server_default=text("5"))
    serviceable_life_reminder_years = db.Column("shelf_life_reminder_years", db.SmallInteger, nullable=False, default=2, server_default=text("2"))

    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=utcnow,
        onupdate=utcnow,
        server_default=func.now()
    )

    updated_by = db.Column(
        db.BigInteger,
        db.ForeignKey("users.user_id", ondelete="SET NULL")
    )

    __table_args__ = (
        CheckConstraint("id = 1", name="ck_system_color_singleton"),
        CheckConstraint(
            "primary_color ~ '^#[0-9A-Fa-f]{6}$'",
            name="ck_system_color_primary_hex"
        ),
        CheckConstraint(
            "secondary_color ~ '^#[0-9A-Fa-f]{6}$'",
            name="ck_system_color_secondary_hex"
        ),
        CheckConstraint("shelf_life_years BETWEEN 1 AND 30", name="ck_system_shelf_life_years"),
        CheckConstraint(
            "shelf_life_reminder_years >= 0 AND shelf_life_reminder_years < shelf_life_years",
            name="ck_system_shelf_life_reminder_years"
        ),
    )

    updater = db.relationship("User", foreign_keys=[updated_by])


class AppearanceImage(db.Model):
    """The uploaded system logo or login background itself, in the database so that every device shows it
    (services/shared/appearance_images.py). path: as in SystemColor. A table of its own: the pages never read it."""

    __tablename__ = "appearance_images"

    kind = db.Column(db.String(20), primary_key=True)
    path = db.Column(db.String(500), nullable=False)
    body = db.Column(db.LargeBinary, nullable=False)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())

    __table_args__ = (CheckConstraint("kind IN ('logo', 'background')", name="ck_appearance_image_kind"),)


class ServiceableLifeItem(db.Model):
    """An item other than a PC that has a serviceable life of its own (services/lab_custodian/serviceable_life_items.py). The PCs' years are
    in SystemColor. Added by migrations/manual/43_serviceable_life_items.sql."""

    __tablename__ = "serviceable_life_items"

    item_id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(50), nullable=False)
    serviceable_life_years = db.Column(db.SmallInteger, nullable=False)
    reminder_years = db.Column(db.SmallInteger, nullable=False)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow, server_default=func.now())
    updated_by = db.Column(db.BigInteger, db.ForeignKey("users.user_id", ondelete="SET NULL"))

    __table_args__ = (
        CheckConstraint("btrim(name) <> ''", name="ck_serviceable_life_item_name"),
        CheckConstraint("serviceable_life_years BETWEEN 1 AND 30", name="ck_serviceable_life_item_years"),
        CheckConstraint("reminder_years >= 0 AND reminder_years < serviceable_life_years", name="ck_serviceable_life_item_reminder"),
        db.Index("ux_serviceable_life_items_name", func.lower(name), unique=True),
    )


class CondemnedEquipment(db.Model):
    """An item of the IT equipment that was condemned (services/lab_custodian/equipment_disposal.py): why, when, by whom and where it was. `place`: its
    place in a laboratory, and under "assessment" the assessment form (equipment_disposal.form_values). Added by migrations/manual/44_condemned_equipment.sql."""

    __tablename__ = "condemned_equipment"

    asset_id = db.Column(db.BigInteger, db.ForeignKey("it_assets.asset_id", ondelete="CASCADE"), primary_key=True, autoincrement=False)
    reason = db.Column(db.String(150), nullable=False)
    previous_location = db.Column(db.String(255))
    place = db.Column(JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb"))
    condemned_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())
    condemned_by = db.Column(db.BigInteger, db.ForeignKey("users.user_id", ondelete="SET NULL"))
    condemned_by_name = db.Column(db.String(255), nullable=False)

    __table_args__ = (
        CheckConstraint("btrim(reason) <> ''", name="ck_condemned_equipment_reason"),
        CheckConstraint("jsonb_typeof(place) = 'object'", name="ck_condemned_equipment_place"),
        db.Index("idx_condemned_equipment_date", condemned_at.desc()),
    )

    @property
    def assessment(self):
        """The assessment form; {} for an item condemned before there was one."""
        return (self.place or {}).get("assessment") or {}


class EquipmentTransfer(db.Model):
    """One transfer of equipment from a laboratory to another or to the Storage Room (services/lab_custodian/equipment_transfers.py), with who is
    accountable for it. Added by migrations/manual/45_equipment_transfers.sql."""

    __tablename__ = "equipment_transfers"

    transfer_id = db.Column(db.BigInteger, primary_key=True)
    report_number = db.Column(db.String(20), nullable=False, unique=True)
    transferred_on = db.Column(db.Date, nullable=False)
    from_place = db.Column(db.String(255), nullable=False)
    to_place = db.Column(db.String(255), nullable=False)
    reason = db.Column(db.Text, nullable=False)
    released_by = db.Column(db.String(150), nullable=False)
    received_by = db.Column(db.String(150), nullable=False)
    approved_by = db.Column(db.String(150))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())
    created_by = db.Column(db.BigInteger, db.ForeignKey("users.user_id", ondelete="SET NULL"))
    created_by_name = db.Column(db.String(255), nullable=False)

    items = db.relationship("EquipmentTransferItem", back_populates="transfer", order_by="EquipmentTransferItem.transfer_item_id",
                            cascade="all, delete-orphan", passive_deletes=True)

    __table_args__ = (db.Index("idx_equipment_transfers_date", transferred_on.desc(), transfer_id.desc()),)


class EquipmentTransferItem(db.Model):
    """An item of a transfer, as it was on that day."""

    __tablename__ = "equipment_transfer_items"

    transfer_item_id = db.Column(db.BigInteger, primary_key=True)
    transfer_id = db.Column(db.BigInteger, db.ForeignKey("equipment_transfers.transfer_id", ondelete="CASCADE"), nullable=False)
    asset_id = db.Column(db.BigInteger, db.ForeignKey("it_assets.asset_id", ondelete="SET NULL"))
    property_number = db.Column(db.String(255), nullable=False)
    description = db.Column(db.Text)
    acquired = db.Column(db.String(50))
    acquisition_cost = db.Column(db.Numeric(14, 2))
    condition = db.Column(db.String(255))
    accountable_person = db.Column(db.String(255))
    from_pc = db.Column(db.String(50))
    to_pc = db.Column(db.String(50))

    transfer = db.relationship("EquipmentTransfer", back_populates="items")

    __table_args__ = (
        db.Index("idx_equipment_transfer_items_transfer", "transfer_id"),
        db.Index("idx_equipment_transfer_items_asset", "asset_id"),
    )


class EquipmentTransferFile(db.Model):
    """A proof of a transfer: an image or a PDF file (services/lab_custodian/transfer_proof.py). Added by
    migrations/manual/48_equipment_transfer_files.sql."""

    __tablename__ = "equipment_transfer_files"

    file_id = db.Column(db.BigInteger, primary_key=True)
    transfer_id = db.Column(db.BigInteger, db.ForeignKey("equipment_transfers.transfer_id", ondelete="CASCADE"), nullable=False)
    file_name = db.Column(db.String(255), nullable=False)
    file_size = db.Column(db.Integer, nullable=False)
    body = db.deferred(db.Column(db.LargeBinary, nullable=False))  # read only when the file is opened
    uploaded_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())
    uploaded_by = db.Column(db.BigInteger, db.ForeignKey("users.user_id", ondelete="SET NULL"))
    uploaded_by_name = db.Column(db.String(255), nullable=False)

    __table_args__ = (db.Index("idx_equipment_transfer_files_transfer", "transfer_id"),)


class InventoryReport(db.Model):
    """An inventory report that was saved (services/lab_custodian/inventory_report.py): every item with its values as they were then. It never
    changes. Added by migrations/manual/50_inventory_reports.sql."""

    __tablename__ = "inventory_reports"

    report_id = db.Column(db.BigInteger, primary_key=True)
    report_year = db.Column(db.Integer, nullable=False)
    item_count = db.Column(db.Integer, nullable=False)
    columns_json = db.deferred(db.Column(db.Text, nullable=False))  # [[key, heading]], in order; read only when the report is opened
    rows_json = db.deferred(db.Column(db.Text, nullable=False))  # [[value of each column]]
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())
    created_by = db.Column(db.BigInteger, db.ForeignKey("users.user_id", ondelete="SET NULL"))
    created_by_name = db.Column(db.String(255), nullable=False)

    __table_args__ = (db.Index("idx_inventory_reports_date", created_at.desc(), report_id.desc()),)


class Department(db.Model):
    __tablename__ = "departments"

    department_id = db.Column(db.BigInteger, primary_key=True)
    department_name = db.Column(db.String(150), nullable=False, unique=True)
    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        server_default=func.current_timestamp(),
    )
    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        server_default=func.current_timestamp(),
    )

    __table_args__ = (
        CheckConstraint(
            "btrim(department_name) <> ''",
            name="ck_departments_department_name",
        ),
    )


class SharedDocument(db.Model):
    __tablename__ = "shared_documents"

    document_id = db.Column(db.BigInteger, primary_key=True)
    file_name = db.Column(db.String(255), nullable=False)
    file_path = db.Column(db.String(500), nullable=False)
    uploaded_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        server_default=func.current_timestamp(),
    )

    __table_args__ = (
        CheckConstraint(
            "btrim(file_name) <> ''",
            name="ck_shared_documents_file_name",
        ),
        CheckConstraint(
            "btrim(file_path) <> ''",
            name="ck_shared_documents_file_path",
        ),
    )


# Procurement Officer models


class ProgramEvent(db.Model):
    __tablename__ = "program_events"

    event_id = db.Column(db.BigInteger, primary_key=True)
    # Event ID shown to people (e.g. 2026-EVT-01); filled in by a database trigger.
    event_code = db.Column(db.String(20), nullable=False, server_default=FetchedValue())
    event_title = db.Column(db.String(200), nullable=False)
    event_description = db.Column(db.Text)
    event_type = db.Column(db.String(50))
    department_id = db.Column(
        db.BigInteger,
        db.ForeignKey("departments.department_id", ondelete="SET NULL")
    )
    start_date = db.Column(db.Date, nullable=False)
    end_date = db.Column(db.Date, nullable=False)
    academic_year = db.Column(db.String(20))
    proposal_lead_days = db.Column(db.Integer)
    submission_status = db.Column(
        db.String(20), nullable=False, default="PENDING", server_default=text("'PENDING'")
    )
    submitted_at = db.Column(db.DateTime(timezone=True))
    submitted_by = db.Column(
        db.BigInteger,
        db.ForeignKey("users.user_id", ondelete="SET NULL")
    )
    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        server_default=func.now()
    )

    notification_schedules = db.relationship(
        "ProcurementEventNotificationSchedule",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="ProcurementEventNotificationSchedule.days_offset",
    )
    event_documents = db.relationship(
        "ProcurementEventDocument",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="ProcurementEventDocument.event_document_id",
    )

    # Archive (soft delete)
    is_deleted = db.Column(db.Boolean, nullable=False, server_default=text("FALSE"))
    deleted_at = db.Column(db.DateTime(timezone=True))
    deleted_by = db.Column(db.BigInteger, db.ForeignKey("users.user_id", ondelete="SET NULL"))
    deleted_by_name = db.Column(db.String(255))
    # Permanently deleted, but other records still refer to this row (services/shared/archive.py).
    purged_at = db.Column(db.DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("is_deleted = (deleted_at IS NOT NULL)", name="ck_program_event_deleted"),
        CheckConstraint("purged_at IS NULL OR is_deleted", name="ck_program_event_purged"),
        UniqueConstraint("event_code", name="uq_program_event_code"),
        CheckConstraint(
            "event_code ~ '^[0-9]{4}-EVT-[0-9]{2,}$'", name="ck_program_event_code"
        ),
        CheckConstraint(
            "end_date >= start_date",
            name="ck_program_event_dates"
        ),
        CheckConstraint(
            "proposal_lead_days IS NULL OR proposal_lead_days BETWEEN 0 AND 365",
            name="ck_program_event_lead_days"
        ),
        CheckConstraint(
            "submission_status IN ('PENDING', 'SUBMITTED')",
            name="ck_program_event_submission_status"
        ),
        CheckConstraint(
            "submission_status = 'PENDING' OR submitted_at IS NOT NULL",
            name="ck_program_event_submitted_at"
        ),
        Index("idx_program_events_dates", "start_date", "end_date"),
        Index("idx_program_events_submission_status", "submission_status"),
    )


class ProcurementEventNotificationSchedule(db.Model):
    """One reminder relative to the event's submission deadline (<0 before, 0 on, >0 after)."""

    __tablename__ = "procurement_event_notification_schedules"

    schedule_id = db.Column(db.BigInteger, primary_key=True)
    event_id = db.Column(
        db.BigInteger,
        db.ForeignKey("program_events.event_id", ondelete="CASCADE"),
        nullable=False,
    )
    days_offset = db.Column(db.Integer, nullable=False)
    created_at = db.Column(
        db.DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("event_id", "days_offset", name="uq_event_notification_offset"),
        CheckConstraint("days_offset BETWEEN -365 AND 365", name="ck_event_notification_offset"),
        Index("idx_event_notification_schedules_event", "event_id"),
    )


class ProcurementEventDocument(db.Model):
    """Links an event to a proposal document stored in shared_documents."""

    __tablename__ = "procurement_event_documents"

    event_document_id = db.Column(db.BigInteger, primary_key=True)
    event_id = db.Column(
        db.BigInteger,
        db.ForeignKey("program_events.event_id", ondelete="CASCADE"),
        nullable=False,
    )
    document_id = db.Column(
        db.BigInteger,
        db.ForeignKey("shared_documents.document_id", ondelete="RESTRICT"),
        nullable=False,
        unique=True,
    )
    uploaded_by = db.Column(
        db.BigInteger,
        db.ForeignKey("users.user_id", ondelete="SET NULL")
    )
    # The official Proposal No. of the document, verified on upload; becomes the number of the proposal when the event is submitted.
    proposal_number = db.Column(db.String(50))

    __table_args__ = (
        UniqueConstraint("event_document_id", "event_id", name="uq_event_document_event"),
        CheckConstraint("proposal_number IS NULL OR (proposal_number ~ '^[A-Za-z0-9]+([./-][A-Za-z0-9]+)*$' "
                        "AND proposal_number ~ '[0-9]' AND char_length(proposal_number) BETWEEN 3 AND 50)",
                        name="ck_event_document_proposal_number"),
    )

    document = db.relationship("SharedDocument")

    __table_args__ = (
        Index("idx_event_documents_event", "event_id"),
    )


class ProcurementActivity(db.Model):
    __tablename__ = "procurement_activities"

    activity_id = db.Column(db.BigInteger, primary_key=True)
    event_id = db.Column(
        db.BigInteger,
        db.ForeignKey("program_events.event_id", ondelete="SET NULL")
    )
    activity_title = db.Column(db.String(200), nullable=False)
    activity_description = db.Column(db.Text)
    proposal_lead_days = db.Column(db.Integer)
    submission_deadline = db.Column(db.DateTime(timezone=True))
    deadline_is_manual = db.Column(
        db.Boolean, nullable=False, server_default=text("false")
    )
    deadline_needs_review = db.Column(
        db.Boolean, nullable=False, server_default=text("false")
    )
    reminder_days_before = db.Column(
        db.ARRAY(db.Integer),
        nullable=False,
        server_default=text("ARRAY[]::INTEGER[]")
    )
    activity_status = db.Column(
        db.String(30), nullable=False, server_default=text("'DRAFT'")
    )
    created_by = db.Column(
        db.BigInteger,
        db.ForeignKey("users.user_id", ondelete="SET NULL")
    )
    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        server_default=func.now()
    )
    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            "activity_status IN ('DRAFT', 'ACTIVE', 'COMPLETED', 'CANCELLED')",
            name="ck_activity_status"
        ),
        CheckConstraint(
            "proposal_lead_days IS NULL OR proposal_lead_days >= 0",
            name="ck_activity_lead_days"
        ),
        CheckConstraint(
            "0 <= ALL(reminder_days_before)",
            name="ck_activity_reminder_days"
        ),
        Index("idx_activities_deadline", "submission_deadline"),
        Index("idx_activities_status", "activity_status"),
    )


class ProcurementActivityDepartment(db.Model):
    __tablename__ = "procurement_activity_departments"

    activity_department_id = db.Column(db.BigInteger, primary_key=True)
    activity_id = db.Column(
        db.BigInteger,
        db.ForeignKey("procurement_activities.activity_id", ondelete="CASCADE"),
        nullable=False
    )
    department_id = db.Column(
        db.BigInteger,
        db.ForeignKey("departments.department_id", ondelete="RESTRICT"),
        nullable=False
    )
    event_head_name = db.Column(db.String(150))
    event_head_email = db.Column(db.String(255))
    proposal_required = db.Column(
        db.Boolean, nullable=False, server_default=text("true")
    )
    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint(
            "activity_id",
            "department_id",
            name="uq_activity_department"
        ),
        Index("idx_activity_departments_department", "department_id"),
    )


class ProcurementActivityHistory(db.Model):
    __tablename__ = "procurement_activity_history"

    history_id = db.Column(db.BigInteger, primary_key=True)
    activity_id = db.Column(
        db.BigInteger,
        db.ForeignKey("procurement_activities.activity_id", ondelete="CASCADE"),
        nullable=False
    )
    changed_by = db.Column(
        db.BigInteger,
        db.ForeignKey("users.user_id", ondelete="SET NULL")
    )
    action_type = db.Column(db.String(50), nullable=False)
    field_name = db.Column(db.String(100))
    old_value = db.Column(db.Text)
    new_value = db.Column(db.Text)
    remarks = db.Column(db.Text)
    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        server_default=func.now()
    )

    __table_args__ = (
        Index("idx_activity_history_activity", "activity_id"),
    )


class ProcurementProposal(db.Model):
    __tablename__ = "procurement_proposals"

    proposal_id = db.Column(db.BigInteger, primary_key=True)
    # Proposal No. shown to people: the official Proposal No. of the document (e.g. 2027-CCSFP-03), verified on the Event
    # page; without one, a code such as 2026-0001 filled in by a database trigger.
    proposal_code = db.Column(db.String(50), nullable=False, server_default=FetchedValue())
    activity_department_id = db.Column(
        db.BigInteger,
        db.ForeignKey(
            "procurement_activity_departments.activity_department_id",
            ondelete="RESTRICT"
        ),
        nullable=True
    )
    # Set when the proposal was created automatically by submitting a Program and Activity Schedule event.
    event_id = db.Column(
        db.BigInteger,
        db.ForeignKey("program_events.event_id", ondelete="RESTRICT")
    )
    # One proposal per uploaded document of a submitted event.
    event_document_id = db.Column(db.BigInteger)
    office_id = db.Column(
        db.BigInteger,
        db.ForeignKey("procurement_offices.office_id", ondelete="RESTRICT"),
        nullable=False,
    )
    # Time of the latest tracking entry; always set together with that entry.
    tracked_at = db.Column(
        db.DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    current_version_id = db.Column(db.BigInteger)
    proposal_status = db.Column(
        db.String(30), nullable=False, server_default=text("'PENDING'")
    )
    submitted_by = db.Column(
        db.BigInteger,
        db.ForeignKey("users.user_id", ondelete="SET NULL")
    )
    submitted_at = db.Column(db.DateTime(timezone=True))
    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        server_default=func.now()
    )
    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        server_default=func.now()
    )

    # Archive (soft delete)
    is_deleted = db.Column(db.Boolean, nullable=False, server_default=text("FALSE"))
    deleted_at = db.Column(db.DateTime(timezone=True))
    deleted_by = db.Column(db.BigInteger, db.ForeignKey("users.user_id", ondelete="SET NULL"))
    deleted_by_name = db.Column(db.String(255))
    deleted_with_event = db.Column(db.Boolean, nullable=False, server_default=text("FALSE"))
    # Permanently deleted, but other records still refer to this row (services/shared/archive.py).
    purged_at = db.Column(db.DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("is_deleted = (deleted_at IS NOT NULL)", name="ck_proposal_deleted"),
        CheckConstraint("purged_at IS NULL OR is_deleted", name="ck_proposal_purged"),
        CheckConstraint("NOT deleted_with_event OR is_deleted", name="ck_proposal_deleted_with_event"),
        UniqueConstraint("proposal_code", name="uq_proposal_code"),
        CheckConstraint("proposal_code ~ '^[A-Za-z0-9]+([./-][A-Za-z0-9]+)*$' AND proposal_code ~ '[0-9]' "
                        "AND char_length(proposal_code) BETWEEN 3 AND 50", name="ck_proposal_code"),
        UniqueConstraint(
            "activity_department_id",
            name="uq_proposal_activity_department"
        ),
        CheckConstraint(
            "activity_department_id IS NOT NULL OR event_id IS NOT NULL",
            name="ck_proposal_source"
        ),
        ForeignKeyConstraint(
            ["event_document_id", "event_id"],
            ["procurement_event_documents.event_document_id",
             "procurement_event_documents.event_id"],
            ondelete="RESTRICT", name="fk_proposal_event_document"
        ),
        CheckConstraint(
            "proposal_status IN ('PENDING', 'SUBMITTED', 'UNDER_REVIEW', "
            "'FOR_REVISION', 'RESUBMITTED', 'ACCEPTED', 'REJECTED')",
            name="ck_proposal_status"
        ),
        Index("idx_proposals_status", "proposal_status"),
        Index(
            "uq_proposal_event_document", "event_document_id", unique=True,
            postgresql_where=text("event_document_id IS NOT NULL")
        ),
        Index("idx_proposals_event", "event_id"),
        Index("idx_proposals_office", "office_id"),
        Index("idx_proposals_tracked_at", "tracked_at"),
    )

    office = db.relationship("ProcurementOffice")
    tracking = db.relationship(
        "ProcurementProposalTracking",
        order_by="ProcurementProposalTracking.tracking_id",
        viewonly=True,
    )


class ProcurementOffice(db.Model):
    """An office a proposal can be routed to (System Configuration > Offices)."""

    __tablename__ = "procurement_offices"

    office_id = db.Column(db.BigInteger, primary_key=True)
    office_name = db.Column(db.String(150), nullable=False)
    is_active = db.Column(db.Boolean, nullable=False, server_default=text("TRUE"))
    is_default = db.Column(db.Boolean, nullable=False, server_default=text("FALSE"))
    sort_order = db.Column(db.Integer, nullable=False, server_default=text("0"))
    created_at = db.Column(
        db.DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at = db.Column(
        db.DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint("BTRIM(office_name) <> ''", name="ck_procurement_office_name"),
        Index(
            "uq_procurement_office_name",
            text("LOWER(REGEXP_REPLACE(BTRIM(office_name), '\\s+', ' ', 'g'))"),
            unique=True,
        ),
        Index(
            "uq_procurement_office_default", "is_default", unique=True,
            postgresql_where=text("is_default")
        ),
    )


class ProcurementProposalTracking(db.Model):
    """Append-only office history of a proposal (immutable by database trigger)."""

    __tablename__ = "procurement_proposal_tracking"

    tracking_id = db.Column(db.BigInteger, primary_key=True)
    proposal_id = db.Column(
        db.BigInteger,
        db.ForeignKey("procurement_proposals.proposal_id", ondelete="RESTRICT"),
        nullable=False,
    )
    previous_office_id = db.Column(
        db.BigInteger,
        db.ForeignKey("procurement_offices.office_id", ondelete="RESTRICT"),
    )
    previous_office_name = db.Column(db.String(150))
    new_office_id = db.Column(
        db.BigInteger,
        db.ForeignKey("procurement_offices.office_id", ondelete="RESTRICT"),
        nullable=False,
    )
    new_office_name = db.Column(db.String(150), nullable=False)
    updated_by = db.Column(
        db.BigInteger, db.ForeignKey("users.user_id", ondelete="SET NULL")
    )
    updated_by_name = db.Column(
        db.String(255), nullable=False, server_default=text("'System'")
    )
    created_at = db.Column(
        db.DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            "(previous_office_id IS NULL) = (previous_office_name IS NULL)",
            name="ck_tracking_previous_pair"
        ),
        CheckConstraint(
            "previous_office_id IS NULL OR previous_office_id <> new_office_id",
            name="ck_tracking_office_changed"
        ),
        Index("idx_proposal_tracking_proposal", "proposal_id", "tracking_id"),
    )


class ProcurementProposalVersion(db.Model):
    __tablename__ = "procurement_proposal_versions"

    version_id = db.Column(db.BigInteger, primary_key=True)
    proposal_id = db.Column(
        db.BigInteger,
        db.ForeignKey("procurement_proposals.proposal_id", ondelete="CASCADE"),
        nullable=False
    )
    document_id = db.Column(
        db.BigInteger,
        db.ForeignKey("shared_documents.document_id", ondelete="RESTRICT"),
        nullable=False
    )
    version_number = db.Column(db.Integer, nullable=False)
    submitted_by = db.Column(
        db.BigInteger,
        db.ForeignKey("users.user_id", ondelete="SET NULL")
    )
    submission_remarks = db.Column(db.Text)
    submitted_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint(
            "proposal_id", "version_number",
            name="uq_proposal_version_number"
        ),
        UniqueConstraint(
            "proposal_id", "version_id",
            name="uq_proposal_version_pair"
        ),
        CheckConstraint(
            "version_number > 0",
            name="ck_proposal_version_number"
        ),
        Index("idx_proposal_versions_proposal", "proposal_id"),
    )


class ProcurementProposalReview(db.Model):
    __tablename__ = "procurement_proposal_reviews"

    review_id = db.Column(db.BigInteger, primary_key=True)
    proposal_id = db.Column(db.BigInteger, nullable=False)
    version_id = db.Column(db.BigInteger, nullable=False)
    reviewed_by = db.Column(
        db.BigInteger,
        db.ForeignKey("users.user_id", ondelete="SET NULL")
    )
    review_status = db.Column(db.String(30), nullable=False)
    review_remarks = db.Column(db.Text)
    reviewed_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        server_default=func.now()
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["proposal_id", "version_id"],
            [
                "procurement_proposal_versions.proposal_id",
                "procurement_proposal_versions.version_id"
            ],
            ondelete="CASCADE",
            name="fk_review_proposal_version"
        ),
        CheckConstraint(
            "review_status IN ('ACCEPTED', 'FOR_REVISION', 'REJECTED')",
            name="ck_review_status"
        ),
        Index("idx_proposal_reviews_proposal", "proposal_id"),
    )


class ProcurementProposalForwarding(db.Model):
    __tablename__ = "procurement_proposal_forwardings"

    forwarding_id = db.Column(db.BigInteger, primary_key=True)
    proposal_id = db.Column(db.BigInteger, nullable=False)
    version_id = db.Column(db.BigInteger, nullable=False)
    destination = db.Column(db.String(200), nullable=False)
    forwarded_by = db.Column(
        db.BigInteger,
        db.ForeignKey("users.user_id", ondelete="SET NULL")
    )
    forwarded_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        server_default=func.now()
    )
    reference_number = db.Column(db.String(100))
    remarks = db.Column(db.Text)
    proof_document_id = db.Column(
        db.BigInteger,
        db.ForeignKey("shared_documents.document_id", ondelete="SET NULL")
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["proposal_id", "version_id"],
            [
                "procurement_proposal_versions.proposal_id",
                "procurement_proposal_versions.version_id"
            ],
            ondelete="CASCADE",
            name="fk_forwarding_proposal_version"
        ),
        Index("idx_proposal_forwardings_proposal", "proposal_id"),
    )


class ApprovedAIP(db.Model):
    __tablename__ = "approved_aip"

    approved_aip_id = db.Column(db.BigInteger, primary_key=True)
    budget_year = db.Column(db.Integer, nullable=False)
    document_id = db.Column(
        db.BigInteger,
        db.ForeignKey("shared_documents.document_id", ondelete="RESTRICT"),
        nullable=False
    )
    reference_number = db.Column(db.String(100))
    approval_date = db.Column(db.Date)
    uploaded_by = db.Column(
        db.BigInteger,
        db.ForeignKey("users.user_id", ondelete="SET NULL")
    )
    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        server_default=func.now()
    )
    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("budget_year", name="uq_approved_aip_budget_year"),
        CheckConstraint("budget_year >= 2000", name="ck_approved_aip_year"),
    )


class SupplementalAIP(db.Model):
    __tablename__ = "supplemental_aip"

    supplemental_aip_id = db.Column(db.BigInteger, primary_key=True)
    approved_aip_id = db.Column(
        db.BigInteger,
        db.ForeignKey("approved_aip.approved_aip_id", ondelete="SET NULL")
    )
    budget_year = db.Column(db.Integer, nullable=False)
    document_id = db.Column(
        db.BigInteger,
        db.ForeignKey("shared_documents.document_id", ondelete="RESTRICT"),
        nullable=False
    )
    reference_number = db.Column(db.String(100))
    approval_date = db.Column(db.Date)
    uploaded_by = db.Column(
        db.BigInteger,
        db.ForeignKey("users.user_id", ondelete="SET NULL")
    )
    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        server_default=func.now()
    )
    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            "budget_year >= 2000",
            name="ck_supplemental_aip_year"
        ),
        Index("idx_supplemental_aip_year", "budget_year"),
    )


class AIPActivity(db.Model):
    __tablename__ = "aip_activities"

    aip_activity_id = db.Column(db.BigInteger, primary_key=True)
    approved_aip_id = db.Column(
        db.BigInteger,
        db.ForeignKey("approved_aip.approved_aip_id", ondelete="CASCADE")
    )
    supplemental_aip_id = db.Column(
        db.BigInteger,
        db.ForeignKey("supplemental_aip.supplemental_aip_id", ondelete="CASCADE")
    )
    activity_code = db.Column(db.String(50))
    activity_name = db.Column(db.String(255), nullable=False)
    description = db.Column(db.Text)
    department_id = db.Column(
        db.BigInteger,
        db.ForeignKey("departments.department_id", ondelete="SET NULL")
    )
    allocated_budget = db.Column(
        db.Numeric(14, 2),
        nullable=False,
        server_default=text("0")
    )
    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        server_default=func.now()
    )
    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            "(approved_aip_id IS NOT NULL AND supplemental_aip_id IS NULL) "
            "OR (approved_aip_id IS NULL AND supplemental_aip_id IS NOT NULL)",
            name="ck_aip_activity_source"
        ),
        CheckConstraint(
            "allocated_budget >= 0",
            name="ck_aip_allocated_budget"
        ),
        Index("idx_aip_activities_department", "department_id"),
    )


class ProcurementProposalAIPAllocation(db.Model):
    __tablename__ = "procurement_proposal_aip_allocations"

    allocation_id = db.Column(db.BigInteger, primary_key=True)
    proposal_id = db.Column(
        db.BigInteger,
        db.ForeignKey("procurement_proposals.proposal_id", ondelete="CASCADE"),
        nullable=False
    )
    aip_activity_id = db.Column(
        db.BigInteger,
        db.ForeignKey("aip_activities.aip_activity_id", ondelete="RESTRICT"),
        nullable=False
    )
    allocated_amount = db.Column(db.Numeric(14, 2), nullable=False)
    remarks = db.Column(db.Text)
    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint(
            "proposal_id", "aip_activity_id",
            name="uq_proposal_aip_activity"
        ),
        CheckConstraint(
            "allocated_amount >= 0",
            name="ck_proposal_aip_amount"
        ),
    )


class ProcurementNotificationSetting(db.Model):
    __tablename__ = "procurement_notification_settings"

    setting_id = db.Column(db.BigInteger, primary_key=True)

    activity_department_id = db.Column(
        db.BigInteger,
        db.ForeignKey(
            "procurement_activity_departments.activity_department_id",
            ondelete="CASCADE"
        ),
        nullable=False,
        unique=True
    )

    email_notifications_enabled = db.Column(
        db.Boolean,
        nullable=False,
        default=True,
        server_default=text("true")
    )

    deadline_reminders_enabled = db.Column(
        db.Boolean,
        nullable=False,
        default=True,
        server_default=text("true")
    )

    overdue_notifications_enabled = db.Column(
        db.Boolean,
        nullable=False,
        default=True,
        server_default=text("true")
    )

    deadline_change_notifications_enabled = db.Column(
        db.Boolean,
        nullable=False,
        default=True,
        server_default=text("true")
    )

    proposal_requirement_change_notifications_enabled = db.Column(
        db.Boolean,
        nullable=False,
        default=True,
        server_default=text("true")
    )

    proposal_submission_notifications_enabled = db.Column(
        db.Boolean,
        nullable=False,
        default=True,
        server_default=text("true")
    )

    notify_procurement_officer = db.Column(
        db.Boolean,
        nullable=False,
        default=False,
        server_default=text("false")
    )

    reminder_days_before = db.Column(
        db.ARRAY(db.Integer),
        nullable=False,
        server_default=text("ARRAY[]::INTEGER[]")
    )

    overdue_reminder_interval_days = db.Column(
        db.Integer,
        nullable=True
    )

    procurement_officer_emails = db.Column(
        db.ARRAY(db.String(255)),
        nullable=False,
        server_default=text("ARRAY[]::VARCHAR[]")
    )

    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=utcnow,
        server_default=func.now()
    )

    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=utcnow,
        onupdate=utcnow,
        server_default=func.now()
    )

    activity_department = db.relationship(
        "ProcurementActivityDepartment",
        backref=db.backref(
            "notification_setting",
            uselist=False,
            cascade="all, delete-orphan"
        )
    )

    __table_args__ = (
        CheckConstraint(
            "overdue_reminder_interval_days IS NULL "
            "OR overdue_reminder_interval_days > 0",
            name="ck_notification_setting_overdue_interval"
        ),
        CheckConstraint(
            "0 <= ALL(reminder_days_before)",
            name="ck_notification_setting_reminder_days"
        ),
        Index(
            "idx_procurement_notification_settings_assignment",
            "activity_department_id"
        ),
    )


class Notification(db.Model):
    __tablename__ = "notifications"

    notification_id = db.Column(db.BigInteger, primary_key=True)

    recipient_user_id = db.Column(
        db.BigInteger,
        db.ForeignKey("users.user_id", ondelete="CASCADE")
    )

    recipient_email = db.Column(db.String(255))

    channel = db.Column(db.String(20), nullable=False)

    event_trigger = db.Column(db.String(100), nullable=False)

    reference_type = db.Column(db.String(50))
    reference_id = db.Column(db.BigInteger)

    title = db.Column(db.String(200), nullable=False)
    message = db.Column(db.Text, nullable=False)

    is_read = db.Column(
        db.Boolean,
        nullable=False,
        server_default=text("false")
    )

    read_at = db.Column(db.DateTime(timezone=True))

    delivery_status = db.Column(
        db.String(20),
        nullable=False,
        server_default=text("'PENDING'")
    )

    scheduled_for = db.Column(db.DateTime(timezone=True))

    sent_at = db.Column(db.DateTime(timezone=True))

    error_message = db.Column(db.Text)

    attempt_count = db.Column(
        db.Integer,
        nullable=False,
        default=0,
        server_default=text("0")
    )

    last_attempt_at = db.Column(db.DateTime(timezone=True))

    next_attempt_at = db.Column(db.DateTime(timezone=True))

    deduplication_key = db.Column(db.String(255))

    provider_message_id = db.Column(db.String(255))

    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        server_default=func.now()
    )

    # Archive (soft delete)
    is_deleted = db.Column(db.Boolean, nullable=False, server_default=text("FALSE"))
    deleted_at = db.Column(db.DateTime(timezone=True))
    deleted_by = db.Column(db.BigInteger, db.ForeignKey("users.user_id", ondelete="SET NULL"))
    deleted_by_name = db.Column(db.String(255))

    __table_args__ = (
        CheckConstraint("is_deleted = (deleted_at IS NOT NULL)", name="ck_notification_deleted"),
        CheckConstraint(
            "channel IN ('IN_SYSTEM', 'EMAIL')",
            name="ck_notification_channel"
        ),
        CheckConstraint(
            "delivery_status IN ('PENDING', 'SENT', 'FAILED')",
            name="ck_notification_delivery_status"
        ),
        CheckConstraint(
            "(channel = 'IN_SYSTEM' AND recipient_user_id IS NOT NULL) "
            "OR (channel = 'EMAIL' AND recipient_email IS NOT NULL)",
            name="ck_notification_recipient"
        ),
        CheckConstraint(
            "attempt_count >= 0",
            name="ck_notification_attempt_count"
        ),
        Index(
            "idx_notifications_user_unread",
            "recipient_user_id",
            "is_read",
            "created_at",
            postgresql_where=text("channel = 'IN_SYSTEM'")
        ),
        Index(
            "idx_notifications_email_status",
            "delivery_status",
            "scheduled_for",
            postgresql_where=text("channel = 'EMAIL'")
        ),
        Index(
            "idx_notifications_email_retry",
            "delivery_status",
            "next_attempt_at",
            postgresql_where=text(
                "channel = 'EMAIL' AND delivery_status IN ('PENDING', 'FAILED')"
            )
        ),
        Index(
            "uq_notifications_deduplication_key",
            "deduplication_key",
            unique=True,
            postgresql_where=text("deduplication_key IS NOT NULL")
        ),
    )


class TermsAndConditions(db.Model):
    __tablename__ = "terms_and_conditions"

    id = db.Column("terms_id", db.BigInteger, primary_key=True)
    record_type = db.Column(db.String(20), nullable=False)
    version_number = db.Column(db.Integer)
    title = db.Column(db.String(255))
    content = db.Column(db.Text, nullable=False)
    published_by = db.Column(db.BigInteger, db.ForeignKey("users.user_id", ondelete="SET NULL"))
    published_at = db.Column(db.DateTime(timezone=True))
    accepted_by = db.Column(db.BigInteger, db.ForeignKey("users.user_id", ondelete="CASCADE"))
    accepted_version_id = db.Column(db.BigInteger, db.ForeignKey("terms_and_conditions.terms_id", ondelete="RESTRICT"))
    accepted_at = db.Column(db.DateTime(timezone=True))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=utcnow)

    __mapper_args__ = {"polymorphic_on": record_type, "polymorphic_identity": "BASE"}


class TermsAndConditionsVersion(TermsAndConditions):
    publisher = db.relationship("User", foreign_keys=[TermsAndConditions.published_by])
    __mapper_args__ = {"polymorphic_identity": "PUBLISHED"}


class TermsAndConditionsDraft(TermsAndConditions):
    __mapper_args__ = {"polymorphic_identity": "DRAFT"}


class TermsAndConditionsAcceptance(TermsAndConditions):
    accepter = db.relationship("User", foreign_keys=[TermsAndConditions.accepted_by])
    accepted_version = db.relationship("TermsAndConditions", remote_side=[TermsAndConditions.id], foreign_keys=[TermsAndConditions.accepted_version_id])
    __mapper_args__ = {"polymorphic_identity": "ACCEPTANCE"}


class RegistrationPosition(db.Model):
    """Positions offered on the registration form. users.position keeps the chosen name as text,
    so deactivating or deleting a row never alters an existing account or historical record."""

    __tablename__ = "registration_positions"

    position_id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    color = db.Column(db.String(7), nullable=False, default="#475569", server_default=text("'#475569'"))
    is_active = db.Column(db.Boolean, nullable=False, default=True, server_default=text("true"))
    sort_order = db.Column(db.Integer, nullable=False, default=0, server_default=text("0"))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow, server_default=func.now())

    __table_args__ = (
        Index("uq_registration_positions_name_lower", func.lower(name), unique=True),
        CheckConstraint("NULLIF(BTRIM(name), '') IS NOT NULL", name="ck_registration_position_name"),
        CheckConstraint("color ~ '^#[0-9A-Fa-f]{6}$'", name="ck_registration_position_color"),
    )


class DeliveryRecord(db.Model):
    """One delivery with many items (Delivery and Acquisition).
    The delivery status is worked out from the items (migrations/manual/16_supplier_deliveries.sql)."""

    __tablename__ = "delivery_records"

    record_id = db.Column(db.BigInteger, primary_key=True)
    # Delivery ID shown to people (e.g. DEL-2026-001); filled in by a database trigger.
    delivery_code = db.Column(db.String(20), nullable=False, server_default=FetchedValue())
    po_reference_no = db.Column(db.String(100))  # kept from older records; no longer entered
    # From when a record held one purchase order file; now empty (po_files, migrations/manual/18_...).
    po_file_name = db.Column(db.String(255))
    po_stored_name = db.Column(db.String(255))
    po_file_size = db.Column(db.BigInteger)
    category = db.Column(db.String(150))
    expected_date = db.Column(db.Date)
    receiving_office = db.Column(db.String(150))  # kept from older records; now entered with each delivery
    remarks = db.Column(db.Text)
    created_by = db.Column(db.BigInteger, db.ForeignKey("users.user_id", ondelete="SET NULL"))
    updated_by = db.Column(db.BigInteger, db.ForeignKey("users.user_id", ondelete="SET NULL"))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=func.now())
    # Archive (soft delete): a deleted record stays here, hidden everywhere but the Archive, so it can be restored.
    is_deleted = db.Column(db.Boolean, nullable=False, default=False, server_default=text("FALSE"))
    deleted_at = db.Column(db.DateTime(timezone=True))
    deleted_by = db.Column(db.BigInteger, db.ForeignKey("users.user_id", ondelete="SET NULL"))
    deleted_by_name = db.Column(db.String(255))
    # Delivery and Acquisition (migrations/manual/26_delivery_acquisition.sql). notice_fields: the details read from the
    # Notice of Delivery, [{key, label, value, review}]; notice_text: everything read from it. acquisition_status:
    # AWAITING until an acquisition is confirmed, then VERIFIED or DISCREPANCY (that of the latest one); NULL for
    # records from before.
    notice_fields = db.Column(JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb"))
    # The columns of the items table, as on the document: [{"key": "no"|"description"|"quantity"|"unit"|None, "label"}].
    item_columns = db.Column(JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb"))
    notice_text = db.Column(db.Text)
    acquisition_status = db.Column(db.String(20))

    items = db.relationship(
        "DeliveryItem", back_populates="record", cascade="all, delete-orphan", passive_deletes=True,
        order_by="DeliveryItem.item_id",
    )
    documents = db.relationship(
        "DeliveryDocument", back_populates="record", cascade="all, delete-orphan", passive_deletes=True,
        order_by="DeliveryDocument.document_id",
    )
    acquisitions = db.relationship(
        "DeliveryAcquisition", back_populates="record", cascade="all, delete-orphan", passive_deletes=True,
        order_by="DeliveryAcquisition.acquisition_id",
    )

    @property
    def from_documents(self):
        """Started from a Notice of Delivery (Delivery and Acquisition), not typed in the older form."""
        return self.acquisition_status is not None

    def notice_value(self, key):
        return next((f.get("value") for f in self.notice_fields or () if f.get("key") == key and f.get("value")), None)

    @property
    def reference(self):
        """How the list names the record: the P.O., Control or P.R. No. of its notice."""
        for key, label in (("po_no", "P.O. No."), ("control_no", "Control No."), ("pr_no", "P.R. No.")):
            value = self.notice_value(key)
            if value:
                return f"{label} {value}"
        return None
    po_files = db.relationship(
        "DeliveryPoFile", back_populates="record", cascade="all, delete-orphan", passive_deletes=True,
        order_by="DeliveryPoFile.file_id",
    )

    @property
    def status(self):
        """PENDING: nothing delivered. DELIVERED: every item fully delivered. PARTIAL: anything in between."""
        if not any(item.delivered_quantity for item in self.items):
            return "PENDING"
        return "DELIVERED" if all(item.is_delivered for item in self.items) else "PARTIAL"

    @property
    def progress_percent(self):
        return _delivery_percent(sum(i.delivered_quantity or 0 for i in self.items), sum(i.quantity for i in self.items))

    __table_args__ = (
        UniqueConstraint("delivery_code", name="uq_delivery_record_code"),
        CheckConstraint("delivery_code ~ '^DEL-[0-9]{4}-[0-9]{3,}$'", name="ck_delivery_record_code"),
        CheckConstraint("BTRIM(category) <> ''", name="ck_delivery_record_category"),
        Index("idx_delivery_records_updated", text("updated_at DESC")),
        Index("idx_delivery_records_expected", "expected_date"),
        Index("idx_delivery_records_deleted", "is_deleted", text("deleted_at DESC")),
        CheckConstraint("is_deleted = (deleted_at IS NOT NULL)", name="ck_delivery_record_deleted"),
    )


class DeliveryPoFile(db.Model):
    """One purchase order file of a delivery record."""

    __tablename__ = "delivery_po_files"

    file_id = db.Column(db.BigInteger, primary_key=True)
    record_id = db.Column(db.BigInteger, db.ForeignKey("delivery_records.record_id", ondelete="CASCADE"), nullable=False)
    file_name = db.Column(db.String(255), nullable=False)
    stored_name = db.Column(db.String(255), nullable=False)
    file_size = db.Column(db.BigInteger)
    uploaded_by = db.Column(db.BigInteger, db.ForeignKey("users.user_id", ondelete="SET NULL"))
    uploaded_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=func.now())

    record = db.relationship("DeliveryRecord", back_populates="po_files")

    __table_args__ = (
        UniqueConstraint("stored_name", name="uq_delivery_po_file_stored"),
        CheckConstraint("BTRIM(file_name) <> ''", name="ck_delivery_po_file_name"),
        Index("idx_delivery_po_files_record", "record_id", "file_id"),
    )


def _delivery_percent(delivered, ordered):
    """Rounded down, so 100% always means everything arrived, and 0% that nothing did."""
    return 0 if not ordered or not delivered else max(1, delivered * 100 // ordered)


class DeliveryItem(db.Model):
    """An item of a delivery record. `quantity` is the Quantity ordered; `delivered_quantity` is the running total
    of its delivery transactions, which the database never lets pass the ordered quantity."""

    __tablename__ = "delivery_items"

    item_id = db.Column(db.BigInteger, primary_key=True)
    record_id = db.Column(
        db.BigInteger, db.ForeignKey("delivery_records.record_id", ondelete="CASCADE"), nullable=False)
    item_name = db.Column(db.String(500), nullable=False)
    quantity = db.Column(db.Integer, nullable=False, server_default=text("1"))
    unit = db.Column(db.String(30))
    unit_cost = db.Column(db.Numeric(14, 2))  # optional; Total is quantity x unit_cost
    aip_reference_number = db.Column(db.String(50))  # Annual Investment Plan reference number
    expense_class = db.Column(db.String(50))  # MOOE, PS, CO...: from the proposal it was imported from
    # Read from the Expected Items List: its No., the row's other columns {heading: value}, the cells as read, and
    # whether the reading was uncertain (shown flagged until the officer reviewed it).
    item_no = db.Column(db.String(30))
    details = db.Column(JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb"))
    source_cells = db.Column(JSONB)
    needs_review = db.Column(db.Boolean, nullable=False, default=False, server_default=text("FALSE"))
    delivered_quantity = db.Column(db.Integer, nullable=False, server_default=text("0"), default=0)
    created_by = db.Column(db.BigInteger, db.ForeignKey("users.user_id", ondelete="SET NULL"))
    updated_by = db.Column(db.BigInteger, db.ForeignKey("users.user_id", ondelete="SET NULL"))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=func.now())

    record = db.relationship("DeliveryRecord", back_populates="items")
    transactions = db.relationship(
        "DeliveryTransaction", back_populates="item", cascade="all, delete-orphan", passive_deletes=True,
        order_by="DeliveryTransaction.transaction_id.desc()",
    )

    @property
    def remaining_quantity(self):
        return max(0, (self.quantity or 0) - (self.delivered_quantity or 0))

    @property
    def is_delivered(self):
        return self.delivered_quantity == self.quantity

    @property
    def progress_percent(self):
        return _delivery_percent(self.delivered_quantity, self.quantity)

    @property
    def total_cost(self):
        """Qty x Unit Cost, or None when the unit cost is not known."""
        return None if self.unit_cost is None else self.unit_cost * (self.quantity or 0)

    __table_args__ = (
        CheckConstraint("BTRIM(item_name) <> ''", name="ck_delivery_item_name"),
        CheckConstraint("unit_cost IS NULL OR unit_cost >= 0", name="ck_delivery_item_unit_cost"),
        CheckConstraint("quantity > 0", name="ck_delivery_item_quantity"),
        CheckConstraint("delivered_quantity >= 0 AND delivered_quantity <= quantity", name="ck_delivery_item_delivered"),
        Index("idx_delivery_items_record", "record_id"),
    )


class DeliveryTransaction(db.Model):
    """A delivery of one item (RECEIVED), or the reversal of one entered by mistake (REVERSED). Never edited after it
    is written. proof_*: the proof of delivery attached to it. Entries from before supplier records may also be
    CREATED, UPDATED, CONFIRMED or CORRECTED, and may carry who received the delivery and its reference number."""

    __tablename__ = "delivery_transactions"

    transaction_id = db.Column(db.BigInteger, primary_key=True)
    item_id = db.Column(db.BigInteger, db.ForeignKey("delivery_items.item_id", ondelete="CASCADE"), nullable=False)
    action = db.Column(db.String(20), nullable=False)
    quantity = db.Column(db.Integer, nullable=False, server_default=text("0"), default=0)
    delivered_total = db.Column(db.Integer, nullable=False, server_default=text("0"), default=0)
    delivery_date = db.Column(db.Date)
    received_by = db.Column(db.String(150))
    receiving_office = db.Column(db.String(150))
    reference_number = db.Column(db.String(100))
    remarks = db.Column(db.Text)
    proof_file_name = db.Column(db.String(255))
    proof_stored_name = db.Column(db.String(255))
    proof_file_size = db.Column(db.BigInteger)
    reverses_id = db.Column(
        db.BigInteger, db.ForeignKey("delivery_transactions.transaction_id", ondelete="CASCADE"))
    # The acquisition that recorded this delivery (Delivery and Acquisition), if any.
    acquisition_id = db.Column(
        db.BigInteger, db.ForeignKey("delivery_acquisitions.acquisition_id", ondelete="SET NULL"))
    created_by = db.Column(db.BigInteger, db.ForeignKey("users.user_id", ondelete="SET NULL"))
    created_by_name = db.Column(db.String(200))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=func.now())

    item = db.relationship("DeliveryItem", back_populates="transactions")

    __table_args__ = (
        CheckConstraint("action IN ('CREATED', 'UPDATED', 'RECEIVED', 'CONFIRMED', 'CORRECTED', 'REVERSED')", name="ck_delivery_tx_action"),
        CheckConstraint("delivered_total >= 0", name="ck_delivery_tx_total"),
        Index("idx_delivery_tx_item", "item_id", text("created_at DESC")),
        Index("uq_delivery_tx_reverses", "reverses_id", unique=True),
    )


class DeliveryAcquisition(db.Model):
    """One verified delivery of a record: the Delivered Items List compared with the expected items and confirmed by
    the Supply and Property Officer. result: COMPLETE, or DISCREPANCY with findings (INCOMPLETE, EXCESS, DIFFERENT);
    comparison: the side-by-side comparison as it was confirmed."""

    __tablename__ = "delivery_acquisitions"

    acquisition_id = db.Column(db.BigInteger, primary_key=True)
    record_id = db.Column(db.BigInteger, db.ForeignKey("delivery_records.record_id", ondelete="CASCADE"), nullable=False)
    result = db.Column(db.String(20), nullable=False)
    findings = db.Column(JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb"))
    comparison = db.Column(JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb"))
    # The columns of the Delivered Items List, as on the document (see DeliveryRecord.item_columns).
    item_columns = db.Column(JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb"))
    delivery_date = db.Column(db.Date)
    remarks = db.Column(db.Text)
    discrepancy_reason = db.Column(db.Text)
    follow_up = db.Column(db.Text)
    confirmed_by = db.Column(db.BigInteger, db.ForeignKey("users.user_id", ondelete="SET NULL"))
    confirmed_by_name = db.Column(db.String(200))
    confirmed_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=func.now())

    record = db.relationship("DeliveryRecord", back_populates="acquisitions")
    rows = db.relationship("DeliveryReceivedRow", back_populates="acquisition", cascade="all, delete-orphan",
                           passive_deletes=True, order_by="DeliveryReceivedRow.position")
    documents = db.relationship("DeliveryDocument", back_populates="acquisition", order_by="DeliveryDocument.document_id")

    __table_args__ = (
        CheckConstraint("result IN ('COMPLETE', 'DISCREPANCY')", name="ck_delivery_acquisition_result"),
        Index("idx_delivery_acquisitions_record", "record_id", "confirmed_at"),
    )


class DeliveryDocument(db.Model):
    """An uploaded document of a delivery record (NOTICE, EXPECTED_LIST, or a DELIVERED_LIST of an acquisition), kept
    in uploads/delivery_documents under stored_name, with what was read from it (extraction)."""

    __tablename__ = "delivery_documents"

    document_id = db.Column(db.BigInteger, primary_key=True)
    record_id = db.Column(db.BigInteger, db.ForeignKey("delivery_records.record_id", ondelete="CASCADE"), nullable=False)
    acquisition_id = db.Column(
        db.BigInteger, db.ForeignKey("delivery_acquisitions.acquisition_id", ondelete="CASCADE"))
    kind = db.Column(db.String(20), nullable=False)
    file_name = db.Column(db.String(255), nullable=False)
    stored_name = db.Column(db.String(255), nullable=False)
    file_size = db.Column(db.BigInteger)
    read_method = db.Column(db.String(60))
    extraction = db.Column(JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb"))
    uploaded_by = db.Column(db.BigInteger, db.ForeignKey("users.user_id", ondelete="SET NULL"))
    uploaded_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=func.now())

    record = db.relationship("DeliveryRecord", back_populates="documents")
    acquisition = db.relationship("DeliveryAcquisition", back_populates="documents")

    __table_args__ = (
        UniqueConstraint("stored_name", name="uq_delivery_document_stored"),
        CheckConstraint("kind IN ('NOTICE', 'EXPECTED_LIST', 'DELIVERED_LIST')", name="ck_delivery_document_kind"),
        CheckConstraint("BTRIM(file_name) <> ''", name="ck_delivery_document_name"),
        Index("idx_delivery_documents_record", "record_id", "document_id"),
    )


class DeliveryReceivedRow(db.Model):
    """A row of a Delivered Items List as the officer reviewed it, and the expected item it matched (match: MATCH,
    SHORT, OVER, DIFFERENT; EXCESS when it was not expected)."""

    __tablename__ = "delivery_received_rows"

    row_id = db.Column(db.BigInteger, primary_key=True)
    acquisition_id = db.Column(
        db.BigInteger, db.ForeignKey("delivery_acquisitions.acquisition_id", ondelete="CASCADE"), nullable=False)
    position = db.Column(db.Integer, nullable=False)
    item_no = db.Column(db.String(30))
    description = db.Column(db.String(500), nullable=False)
    quantity = db.Column(db.Integer)
    unit = db.Column(db.String(30))
    details = db.Column(JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb"))
    source_cells = db.Column(JSONB)
    needs_review = db.Column(db.Boolean, nullable=False, default=False, server_default=text("FALSE"))
    matched_item_id = db.Column(db.BigInteger, db.ForeignKey("delivery_items.item_id", ondelete="SET NULL"))
    match = db.Column(db.String(20))
    note = db.Column(db.Text)

    acquisition = db.relationship("DeliveryAcquisition", back_populates="rows")

    __table_args__ = (
        CheckConstraint("quantity IS NULL OR quantity >= 0", name="ck_delivery_received_quantity"),
        CheckConstraint("BTRIM(description) <> ''", name="ck_delivery_received_description"),
        CheckConstraint("match IS NULL OR match IN ('MATCH', 'SHORT', 'OVER', 'DIFFERENT', 'EXCESS')",
                        name="ck_delivery_received_match"),
        Index("idx_delivery_received_rows_acquisition", "acquisition_id", "position"),
    )


class ItAssetImport(db.Model):
    """One imported Excel, PDF or CSV file of property records (IT Equipment Management, Laboratory Custodian), with its own
    display: report holds its columns and rows as JSON, each row with the asset it is connected to
    (services/lab_custodian/asset_imports.py). The file itself is kept in uploads/it_asset_imports under stored_name."""

    __tablename__ = "it_asset_imports"

    import_id = db.Column(db.BigInteger, primary_key=True)
    file_name = db.Column(db.String(255), nullable=False)
    stored_name = db.Column(db.String(255), nullable=False)
    file_size = db.Column(db.BigInteger)
    sheet_name = db.Column(db.String(150))
    column_map = db.Column(db.Text)
    total_rows = db.Column(db.Integer, nullable=False, default=0, server_default=text("0"))
    added_count = db.Column(db.Integer, nullable=False, default=0, server_default=text("0"))
    updated_count = db.Column(db.Integer, nullable=False, default=0, server_default=text("0"))
    unchanged_count = db.Column(db.Integer, nullable=False, default=0, server_default=text("0"))
    skipped_count = db.Column(db.Integer, nullable=False, default=0, server_default=text("0"))
    report = db.Column(db.Text)
    imported_by = db.Column(db.BigInteger, db.ForeignKey("users.user_id", ondelete="SET NULL"))
    imported_by_name = db.Column(db.String(255))
    imported_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())

    __table_args__ = (
        UniqueConstraint("stored_name", name="uq_it_asset_import_stored"),
        CheckConstraint("BTRIM(file_name) <> ''", name="ck_it_asset_import_name"),
        Index("idx_it_asset_imports_at", text("imported_at DESC")),
    )


class ItAsset(db.Model):
    """A laboratory IT asset of the master inventory, identified by its Property Number. Official fields come only
    from imports; condition, location, accountable person, assigned user and remarks can also be edited. Never deleted."""

    __tablename__ = "it_assets"

    asset_id = db.Column(db.BigInteger, primary_key=True)
    property_number = db.Column(db.String(100), nullable=False)
    old_property_code = db.Column(db.String(100))
    new_property_code = db.Column(db.String(100))
    description = db.Column(db.Text)
    acquisition_year = db.Column(db.SmallInteger)  # only the year is kept
    acquisition_date_text = db.Column(db.String(100))
    acquisition_cost = db.Column(db.Numeric(14, 2))
    accountable_person = db.Column(db.String(255))
    assigned_to = db.Column(db.String(255))
    office = db.Column(db.String(255))
    location = db.Column(db.String(255))
    condition = db.Column(db.String(100))
    remarks = db.Column(db.Text)
    first_import_id = db.Column(db.BigInteger, db.ForeignKey("it_asset_imports.import_id", ondelete="SET NULL"))
    last_import_id = db.Column(db.BigInteger, db.ForeignKey("it_asset_imports.import_id", ondelete="SET NULL"))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())
    updated_by = db.Column(db.BigInteger, db.ForeignKey("users.user_id", ondelete="SET NULL"))
    # The laboratory station the asset is at, and what it is there (System Unit, Monitor, ...).
    station_id = db.Column(db.BigInteger, db.ForeignKey("lab_stations.station_id", ondelete="SET NULL"))
    station_slot = db.Column(db.String(20))

    first_import = db.relationship("ItAssetImport", foreign_keys=[first_import_id])
    station = db.relationship("LabStation", back_populates="assets")
    last_import = db.relationship("ItAssetImport", foreign_keys=[last_import_id])

    __table_args__ = (
        CheckConstraint("BTRIM(property_number) <> ''", name="ck_it_asset_property_number"),
        CheckConstraint("acquisition_cost IS NULL OR acquisition_cost >= 0", name="ck_it_asset_cost"),
        CheckConstraint("acquisition_year IS NULL OR acquisition_year BETWEEN 1900 AND 2100",
                        name="ck_it_asset_acquisition_year"),
        Index("uq_it_assets_property_number", func.lower(property_number), unique=True),
        Index("idx_it_assets_acquisition_year", "acquisition_year"),
        Index("idx_it_assets_office", "office"),
        Index("idx_it_assets_location", "location"),
        CheckConstraint(
            "(station_id IS NULL AND station_slot IS NULL) OR (station_id IS NOT NULL AND station_slot ~ "
            "'^[a-z0-9_]{1,20}$')", name="ck_it_asset_station_slot"),  # a column of its laboratory
        Index("uq_it_assets_station_slot", "station_id", "station_slot", unique=True,
              postgresql_where=text("station_id IS NOT NULL")),
    )


class Laboratory(db.Model):
    """A computer laboratory of the Laboratory Custodian, with its stations."""

    __tablename__ = "laboratories"

    lab_id = db.Column(db.BigInteger, primary_key=True)
    name = db.Column(db.String(150), nullable=False)
    room = db.Column(db.String(255))
    building = db.Column(db.String(255))
    # The equipment columns of its stations: [{"key", "label"}]; [] = the usual five (services/lab_custodian/laboratories.py).
    station_columns = db.Column(JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb"))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())
    updated_by = db.Column(db.BigInteger, db.ForeignKey("users.user_id", ondelete="SET NULL"))

    stations = db.relationship("LabStation", back_populates="lab", cascade="all, delete-orphan", passive_deletes=True,
                               order_by="(LabStation.position, LabStation.station_id)")

    __table_args__ = (
        CheckConstraint("BTRIM(name) <> ''", name="ck_laboratory_name"),
        CheckConstraint("jsonb_typeof(station_columns) = 'array'", name="ck_laboratory_station_columns"),
        Index("uq_laboratories_name", func.lower(name), unique=True),
    )


class LaboratoryItem(db.Model):
    """An item of a laboratory that is at no PC: an air conditioner, a printer, ... (services/lab_custodian/laboratory_items.py). Added by
    migrations/manual/46_laboratory_items.sql."""

    __tablename__ = "laboratory_items"

    asset_id = db.Column(db.BigInteger, db.ForeignKey("it_assets.asset_id", ondelete="CASCADE"), primary_key=True, autoincrement=False)
    lab_id = db.Column(db.BigInteger, db.ForeignKey("laboratories.lab_id", ondelete="CASCADE"), nullable=False)
    assigned_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())
    assigned_by = db.Column(db.BigInteger, db.ForeignKey("users.user_id", ondelete="SET NULL"))

    __table_args__ = (Index("idx_laboratory_items_lab", "lab_id"),)


class PcComponent(db.Model):
    """A component added to the usual list of a PC, or (removed) taken off it (services/lab_custodian/pc_components.py). Added by
    migrations/manual/47_pc_components.sql."""

    __tablename__ = "pc_components"

    component_id = db.Column(db.BigInteger, primary_key=True)
    name = db.Column(db.String(50), nullable=False)
    component_group = db.Column(db.String(30), nullable=False)
    standard_key = db.Column(db.String(40), unique=True)  # of a usual component
    removed = db.Column(db.Boolean, nullable=False, default=False, server_default=text("false"))
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow, server_default=func.now())
    updated_by = db.Column(db.BigInteger, db.ForeignKey("users.user_id", ondelete="SET NULL"))

    __table_args__ = (Index("uq_pc_components_name", func.lower(name), unique=True),)


class LabStation(db.Model):
    """One computer station of a laboratory (PC-01, PC-02, ...) and its condition."""

    __tablename__ = "lab_stations"

    station_id = db.Column(db.BigInteger, primary_key=True)
    lab_id = db.Column(db.BigInteger, db.ForeignKey("laboratories.lab_id", ondelete="CASCADE"), nullable=False)
    name = db.Column(db.String(50), nullable=False)
    position = db.Column(db.Integer, nullable=False, default=0, server_default=text("0"))
    condition = db.Column(db.String(100))
    # The values of its laboratory's text columns (from an imported file: CLEAN, ISSUES, ...): {column key: text}.
    details = db.Column(JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb"))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())
    updated_by = db.Column(db.BigInteger, db.ForeignKey("users.user_id", ondelete="SET NULL"))

    lab = db.relationship("Laboratory", back_populates="stations")
    assets = db.relationship("ItAsset", back_populates="station", passive_deletes=True)

    __table_args__ = (
        CheckConstraint("BTRIM(name) <> ''", name="ck_lab_station_name"),
        CheckConstraint("jsonb_typeof(details) = 'object'", name="ck_lab_station_details"),
        Index("uq_lab_stations_name", "lab_id", func.lower(name), unique=True),
        Index("idx_lab_stations_lab", "lab_id", "position"),
    )


class MaintenanceSchedule(db.Model):
    """How often a group of IT assets needs maintenance (every so many months, or weeks as a negative number) and the work to do
    (services/lab_custodian/asset_maintenance.py)."""

    __tablename__ = "maintenance_schedules"

    schedule_id = db.Column(db.BigInteger, primary_key=True)
    name = db.Column(db.String(150), nullable=False)
    interval_months = db.Column(db.SmallInteger, nullable=False)
    tasks = db.Column(db.Text)  # one a line
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())
    updated_by = db.Column(db.BigInteger, db.ForeignKey("users.user_id", ondelete="SET NULL"))

    __table_args__ = (
        CheckConstraint("BTRIM(name) <> ''", name="ck_maintenance_schedule_name"),
        CheckConstraint("interval_months BETWEEN -60 AND 60 AND interval_months <> 0", name="ck_maintenance_schedule_interval"),
        Index("uq_maintenance_schedules_name", func.lower(name), unique=True),
    )


class AssetMaintenance(db.Model):
    """The schedule an IT asset follows and when its next maintenance is due. An asset without a row has no schedule."""

    __tablename__ = "asset_maintenance"

    asset_id = db.Column(db.BigInteger, db.ForeignKey("it_assets.asset_id", ondelete="CASCADE"), primary_key=True,
                         autoincrement=False)
    schedule_id = db.Column(db.BigInteger, db.ForeignKey("maintenance_schedules.schedule_id", ondelete="CASCADE"),
                            nullable=False)
    next_due = db.Column(db.Date, nullable=False)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())
    updated_by = db.Column(db.BigInteger, db.ForeignKey("users.user_id", ondelete="SET NULL"))

    schedule = db.relationship("MaintenanceSchedule")

    __table_args__ = (
        Index("idx_asset_maintenance_due", "next_due"),
        Index("idx_asset_maintenance_schedule", "schedule_id"),
    )


class MaintenanceRecord(db.Model):
    """One maintenance done on one IT asset. Keeps the schedule's name and the due date as they were."""

    __tablename__ = "maintenance_records"

    record_id = db.Column(db.BigInteger, primary_key=True)
    asset_id = db.Column(db.BigInteger, db.ForeignKey("it_assets.asset_id", ondelete="CASCADE"), nullable=False)
    done_on = db.Column(db.Date, nullable=False)
    due_on = db.Column(db.Date)
    schedule_name = db.Column(db.String(150))
    work_done = db.Column(db.Text, nullable=False)
    condition = db.Column(db.String(100))
    performed_by = db.Column(db.String(255), nullable=False)
    remarks = db.Column(db.Text)
    recorded_by = db.Column(db.BigInteger, db.ForeignKey("users.user_id", ondelete="SET NULL"))
    recorded_by_name = db.Column(db.String(255))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())

    asset = db.relationship("ItAsset")

    __table_args__ = (
        CheckConstraint("BTRIM(work_done) <> ''", name="ck_maintenance_record_work"),
        CheckConstraint("BTRIM(performed_by) <> ''", name="ck_maintenance_record_person"),
        Index("idx_maintenance_records_asset", "asset_id", text("done_on DESC")),
        Index("idx_maintenance_records_done", text("done_on DESC")),
    )


class PropertyRecord(db.Model):
    """One record of Property and MOOE or of Common-Use Supplies (Supply and Property Officer), imported from a file.
    cells: the columns of its file in their order, as [[name, value], ...] (services/property_manager/property_records.py)."""

    __tablename__ = "property_records"

    record_id = db.Column(db.BigInteger, primary_key=True)
    section = db.Column(db.String(20), nullable=False)
    cells = db.Column(JSONB, nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())
    updated_by = db.Column(db.BigInteger, db.ForeignKey("users.user_id", ondelete="SET NULL"))

    __table_args__ = (
        CheckConstraint("section IN ('PROPERTY_MOOE', 'COMMON_USE')", name="ck_property_record_section"),
        CheckConstraint("jsonb_typeof(cells) = 'array'", name="ck_property_record_cells"),
        Index("idx_property_records_section", "section", "record_id"),
    )


class TransferHistory(db.Model):
    """One file imported to or exported from the system (services/shared/transfer_history.py). role: whose history it is in.
    The file is kept in TransferFile, and in uploads/transfer_history under stored_name. filters: those an exported list had, as
    [[label, value], ...]. Never edited or deleted."""

    __tablename__ = "transfer_history"

    transfer_id = db.Column(db.BigInteger, primary_key=True)
    kind = db.Column(db.String(10), nullable=False)
    role = db.Column(db.String(100), nullable=False)
    page = db.Column(db.String(100), nullable=False)
    file_name = db.Column(db.String(255), nullable=False)
    stored_name = db.Column(db.String(255))
    file_size = db.Column(db.BigInteger)
    total_rows = db.Column(db.Integer, nullable=False, default=0, server_default=text("0"))
    added_count = db.Column(db.Integer, nullable=False, default=0, server_default=text("0"))
    updated_count = db.Column(db.Integer, nullable=False, default=0, server_default=text("0"))
    unchanged_count = db.Column(db.Integer, nullable=False, default=0, server_default=text("0"))
    skipped_count = db.Column(db.Integer, nullable=False, default=0, server_default=text("0"))
    filters = db.Column(JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb"))
    done_by = db.Column(db.BigInteger, db.ForeignKey("users.user_id", ondelete="SET NULL"))
    done_by_name = db.Column(db.String(255), nullable=False)
    done_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())

    __table_args__ = (
        UniqueConstraint("stored_name", name="uq_transfer_history_stored"),
        CheckConstraint("kind IN ('IMPORT', 'EXPORT')", name="ck_transfer_history_kind"),
        Index("idx_transfer_history_role", func.lower(role), done_at.desc()),
        Index("idx_transfer_history_at", done_at.desc()),
    )


class TransferFile(db.Model):
    """The file of a TransferHistory, in the database so that every device can download it. A table of its own: the lists
    never read it."""

    __tablename__ = "transfer_files"

    transfer_id = db.Column(db.BigInteger, db.ForeignKey("transfer_history.transfer_id", ondelete="CASCADE"), primary_key=True,
                            autoincrement=False)
    body = db.Column(db.LargeBinary, nullable=False)


class DeletedRecord(db.Model):
    """A deleted laboratory, maintenance or maintenance record of the Laboratory Custodian, kept whole in `data` for the Archive
    (services/shared/deleted_records.py)."""

    __tablename__ = "deleted_records"

    deleted_id = db.Column(db.BigInteger, primary_key=True)
    kind = db.Column(db.String(30), nullable=False)
    title = db.Column(db.String(255), nullable=False)
    summary = db.Column(db.String(500), nullable=False, default="", server_default=text("''"))  # the line under the title
    details = db.Column(db.Text, nullable=False, default="", server_default=text("''"))  # more words to search in
    data = db.Column(JSONB, nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False)  # of the record itself
    deleted_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())
    deleted_by = db.Column(db.BigInteger, db.ForeignKey("users.user_id", ondelete="SET NULL"))
    deleted_by_name = db.Column(db.String(255), nullable=False)

    is_deleted = True  # as the other records of an Archive

    __table_args__ = (
        CheckConstraint("kind IN ('LABORATORY', 'MAINTENANCE', 'MAINTENANCE_RECORD')", name="ck_deleted_record_kind"),
        CheckConstraint("jsonb_typeof(data) = 'object'", name="ck_deleted_record_data"),
        Index("idx_deleted_records_kind", "kind", deleted_at.desc()),
    )


class SupplyDistribution(db.Model):
    """One distribution of common-use supplies (services/property_manager/supply_distribution.py): when, for which semester, and how many
    people it served. A deleted one is only marked, for the Archive."""

    __tablename__ = "supply_distributions"

    distribution_id = db.Column(db.BigInteger, primary_key=True)
    distributed_on = db.Column(db.Date, nullable=False)
    school_year = db.Column(db.String(9), nullable=False)
    semester = db.Column(db.String(10), nullable=False)
    served = db.Column(db.String(10), nullable=False)
    group_name = db.Column(db.String(150), nullable=False, default="", server_default=text("''"))  # "": all of them
    people = db.Column(db.Integer, nullable=False)
    remarks = db.Column(db.Text, nullable=False, default="", server_default=text("''"))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())
    created_by = db.Column(db.BigInteger, db.ForeignKey("users.user_id", ondelete="SET NULL"))
    created_by_name = db.Column(db.String(255), nullable=False)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())
    is_deleted = db.Column(db.Boolean, nullable=False, default=False, server_default=text("false"))
    deleted_at = db.Column(db.DateTime(timezone=True))
    deleted_by = db.Column(db.BigInteger, db.ForeignKey("users.user_id", ondelete="SET NULL"))
    deleted_by_name = db.Column(db.String(255))

    items = db.relationship("SupplyDistributionItem", order_by="SupplyDistributionItem.item_id", cascade="all, delete-orphan",
                            passive_deletes=True, back_populates="distribution")

    __table_args__ = (
        CheckConstraint("school_year ~ '^[0-9]{4}-[0-9]{4}$'", name="ck_supply_distribution_year"),
        CheckConstraint("semester IN ('FIRST', 'SECOND', 'SUMMER')", name="ck_supply_distribution_semester"),
        CheckConstraint("served IN ('EMPLOYEES', 'STUDENTS')", name="ck_supply_distribution_served"),
        CheckConstraint("people > 0", name="ck_supply_distribution_people"),
        Index("idx_supply_distributions_date", distributed_on.desc(), distribution_id.desc()),
    )


class SupplyDistributionItem(db.Model):
    """One item of a distribution. left_over: not used; lacking: how much more was needed. stock_taken: what was subtracted
    from Common-Use Supplies, as [[record_id, quantity], ...]."""

    __tablename__ = "supply_distribution_items"

    item_id = db.Column(db.BigInteger, primary_key=True)
    distribution_id = db.Column(db.BigInteger, db.ForeignKey("supply_distributions.distribution_id", ondelete="CASCADE"), nullable=False)
    name = db.Column(db.String(255), nullable=False)
    unit = db.Column(db.String(50), nullable=False)
    quantity = db.Column(db.Numeric(14, 2), nullable=False)
    left_over = db.Column(db.Numeric(14, 2), nullable=False, default=0, server_default=text("0"))
    lacking = db.Column(db.Numeric(14, 2), nullable=False, default=0, server_default=text("0"))
    stock_taken = db.Column(JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb"))

    distribution = db.relationship("SupplyDistribution", back_populates="items")

    __table_args__ = (
        CheckConstraint("BTRIM(name) <> '' AND BTRIM(unit) <> ''", name="ck_supply_distribution_item_name"),
        CheckConstraint("quantity > 0 AND lacking >= 0 AND left_over >= 0 AND left_over <= quantity",
                        name="ck_supply_distribution_item_quantity"),
        CheckConstraint("jsonb_typeof(stock_taken) = 'array'", name="ck_supply_distribution_item_taken"),
        Index("idx_supply_distribution_items", "distribution_id", "item_id"),
    )
