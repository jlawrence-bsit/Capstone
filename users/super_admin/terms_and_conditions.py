"""Terms & Conditions (Super Administrator). Moved unchanged from the Administrator panel."""

from flask import abort, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user
from werkzeug.exceptions import HTTPException

from auth.authentication import super_admin_required

from database.connection import db
from database.models import (
    TermsAndConditionsDraft,
    TermsAndConditionsVersion,
    utcnow,
)
from users.admin.routes import _log

from . import superadmin_bp


# Terms and Conditions helpers

def _latest_terms_version():
    return (
        TermsAndConditionsVersion.query
        .order_by(
            TermsAndConditionsVersion.version_number.desc()
        )
        .first()
    )


def _get_terms_draft():
    draft = TermsAndConditionsDraft.query.first()

    if draft is None:
        latest = _latest_terms_version()

        draft = TermsAndConditionsDraft(
            title="Terms and Conditions",
            content=latest.content if latest else "",
        )

        db.session.add(draft)
        db.session.flush()

    return draft


def _lock_terms_draft():
    """Lock the singleton draft row for T&C transactions."""
    draft = (
        TermsAndConditionsDraft.query
        .with_for_update()
        .first()
    )

    if draft is None:
        draft = _get_terms_draft()
        db.session.flush()

        draft = (
            TermsAndConditionsDraft.query
            .with_for_update()
            .first()
        )

    if draft is None:
        raise RuntimeError(
            "The Terms and Conditions draft record could not be initialized."
        )

    return draft


def _render_terms_settings():
    latest = _latest_terms_version()
    draft = _get_terms_draft()

    history = (
        TermsAndConditionsVersion.query
        .order_by(
            TermsAndConditionsVersion.version_number.desc()
        )
        .all()
    )

    return render_template(
        "super_admin/terms.html",
        nav="terms",
        latest=latest,
        draft=draft,
        history=history,
    )


# Terms and Conditions settings

@superadmin_bp.route("/settings/terms")
@super_admin_required
def terms_settings():
    try:
        response = _render_terms_settings()
        db.session.commit()
        return response

    except Exception:
        db.session.rollback()
        current_app.logger.exception(
            "Unable to load Terms and Conditions settings"
        )
        flash(
            "Terms and Conditions settings could not be loaded.",
            "error",
        )
        return redirect(url_for("superadmin.dashboard"))


@superadmin_bp.route(
    "/settings/terms/draft",
    methods=["POST"],
)
@super_admin_required
def save_terms_draft():
    content = request.form.get("content", "")

    if not isinstance(content, str):
        abort(400)

    content = content.strip()

    if not content:
        flash(
            "Terms and Conditions draft cannot be empty.",
            "error",
        )
        return redirect(url_for("superadmin.terms_settings"))

    if len(content) > 100000:
        flash(
            "Terms and Conditions content must not exceed 100,000 characters.",
            "error",
        )
        return redirect(url_for("superadmin.terms_settings"))

    try:
        draft = _lock_terms_draft()
        draft.content = content
        draft.updated_at = utcnow()

        latest = _latest_terms_version()

        _log(
            "TERMS_DRAFT_SAVED",
            None,
            (
                "Administrator saved the Terms and Conditions draft. "
                f"Current published version: "
                f"{latest.version_number if latest else 'None'}"
            ),
        )

        db.session.commit()

        flash(
            "Terms and Conditions draft saved successfully.",
            "success",
        )

    except Exception:
        db.session.rollback()
        current_app.logger.exception(
            "Terms and Conditions draft save failed"
        )
        flash(
            "Terms and Conditions draft could not be saved.",
            "error",
        )

    return redirect(url_for("superadmin.terms_settings"))


@superadmin_bp.route(
    "/settings/terms/publish",
    methods=["POST"],
)
@super_admin_required
def publish_terms():
    try:
        # Serialize publication with registration and other T&C changes.
        draft = _lock_terms_draft()
        content = (draft.content or "").strip()

        if not content:
            db.session.rollback()
            flash(
                "Save non-empty Terms and Conditions content before publishing.",
                "error",
            )
            return redirect(url_for("superadmin.terms_settings"))

        if len(content) > 100000:
            db.session.rollback()
            flash(
                "Terms and Conditions content must not exceed 100,000 characters.",
                "error",
            )
            return redirect(url_for("superadmin.terms_settings"))

        latest = _latest_terms_version()

        next_version = (
            latest.version_number + 1
            if latest
            else 1
        )

        published = TermsAndConditionsVersion(
            version_number=next_version,
            title="Terms and Conditions",
            content=content,
            published_by=current_user.id,
            published_at=utcnow(),
        )

        db.session.add(published)

        _log(
            "TERMS_VERSION_PUBLISHED",
            None,
            f"Published Terms and Conditions version {next_version}.",
        )

        db.session.commit()

        flash(
            f"Terms and Conditions version {next_version} published successfully.",
            "success",
        )

    except Exception:
        db.session.rollback()
        current_app.logger.exception(
            "Terms and Conditions publication failed"
        )
        flash(
            "Terms and Conditions could not be published.",
            "error",
        )

    return redirect(url_for("superadmin.terms_settings"))


@superadmin_bp.route(
    "/settings/terms/restore/<int:version_id>",
    methods=["POST"],
)
@super_admin_required
def restore_terms(version_id):
    try:
        source = db.session.get(
            TermsAndConditionsVersion,
            version_id,
        )

        if source is None:
            abort(404)

        # Serialize restoration with publication and registration.
        _lock_terms_draft()

        latest = _latest_terms_version()

        next_version = (
            latest.version_number + 1
            if latest
            else 1
        )

        restored_content = source.content

        new_version = TermsAndConditionsVersion(
            version_number=next_version,
            title="Terms and Conditions",
            content=restored_content,
            published_by=current_user.id,
            published_at=utcnow(),
        )

        db.session.add(new_version)

        draft = TermsAndConditionsDraft.query.first()

        if draft is None:
            raise RuntimeError(
                "The Terms and Conditions draft record is missing."
            )

        draft.content = restored_content
        draft.updated_at = utcnow()

        _log(
            "TERMS_VERSION_RESTORED",
            None,
            (
                f"Restored content from Terms and Conditions version "
                f"{source.version_number} and published it as new "
                f"version {next_version}."
            ),
        )

        db.session.commit()

        flash(
            (
                f"Version {source.version_number} was restored and "
                f"published as new version {next_version}."
            ),
            "success",
        )

    except HTTPException:
        db.session.rollback()
        raise

    except Exception:
        db.session.rollback()

        current_app.logger.exception(
            "Terms and Conditions restoration failed"
        )

        flash(
            "The selected Terms and Conditions version could not be restored.",
            "error",
        )

    return redirect(url_for("superadmin.terms_settings"))


