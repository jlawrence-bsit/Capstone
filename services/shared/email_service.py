
"""Centralized Resend email delivery. Email failures never roll back app transactions."""

import logging
from dataclasses import dataclass

from flask import current_app, render_template, render_template_string

log = logging.getLogger(__name__)


@dataclass
class EmailResult:
    ok: bool
    message: str
    configured: bool = True
    email_id: str | None = None
    detail: str = ""  # what the email service answered to a failed request; for the Super Administrator only


def is_configured():
    config = current_app.config
    return bool(config.get("RESEND_API_KEY") and config.get("MAIL_FROM"))


def _send_email(to_email, subject, html):
    if not is_configured():
        return EmailResult(
            False,
            "Email is not configured; no email was sent.",
            False
        )

    try:
        import resend

        config = current_app.config
        mail_from = config["MAIL_FROM"]

        sender = (
            mail_from
            if "<" in mail_from
            else f"{config.get('MAIL_FROM_NAME', 'CCSFP')} <{mail_from}>"
        )

        resend.api_key = config["RESEND_API_KEY"]

        result = resend.Emails.send({
            "from": sender,
            "to": [to_email],
            "subject": subject,
            "html": html,
        })

        email_id = (
            result.get("id")
            if isinstance(result, dict)
            else getattr(result, "id", None)
        )

        return EmailResult(
            bool(email_id),
            "Email accepted by Resend." if email_id else
            "Resend did not confirm the email request.",
            True,
            email_id
        )

    except Exception as exc:
        log.exception("Resend email delivery failed.")
        return EmailResult(
            False,
            "Email delivery failed. Check the server configuration.",
            detail=" ".join(str(exc).split())[:300],
        )


def _send(to_email, subject, template, **context):
    if not is_configured():
        return EmailResult(
            False,
            "Email is not configured; no email was sent.",
            False
        )

    try:
        html = render_template(template, **context)
        return _send_email(to_email, subject, html)

    except Exception:
        log.exception("Email rendering failed for template %s.", template)
        return EmailResult(
            False,
            "Email delivery failed. Check the server configuration."
        )


def send_otp_email(user, code, purpose):
    if purpose == "registration":
        subject = "Verify your CCSFP email address"
        heading = "Email verification"
    else:
        subject = "Your CCSFP password reset code"
        heading = "Password reset verification"

    return _send(
        user.email,
        subject,
        "emails/otp.html",
        user=user,
        code=code,
        purpose_label=heading,
        expiry=current_app.config["OTP_EXPIRY_MINUTES"]
    )


def send_approval_email(user):
    return _send(
        user.email,
        "Your CCSFP registration was approved",
        "emails/registration_approved.html",
        user=user,
        login_url=f"{current_app.config['APP_BASE_URL']}/login"
    )


def send_rejection_email(user):
    return _send(
        user.email,
        "Update on your CCSFP registration",
        "emails/registration_rejected.html",
        user=user,
        reason=user.rejection_reason
    )


def send_password_changed_email(user):
    return _send(
        user.email,
        "Your CCSFP password was changed",
        "emails/password_changed.html",
        user=user
    )


def send_procurement_deadline_reminder_email(
    recipient_email,
    event_title,
    activity_title,
    deadline,
    days_before
):
    if days_before == 0:
        reminder_text = "The submission deadline is today."
    elif days_before == 1:
        reminder_text = "The submission deadline is tomorrow."
    else:
        reminder_text = (
            f"The submission deadline is in {days_before} days."
        )

    deadline_text = deadline.strftime("%B %d, %Y at %I:%M %p")

    html_template = """
    <!DOCTYPE html>
    <html>
    <head>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
    </head>
    <body style="margin:0;padding:24px;background:#f4f5f8;
                 font-family:Arial,sans-serif;color:#172033;">
        <div style="max-width:600px;margin:0 auto;background:#ffffff;
                    border:1px solid #e5e7eb;border-radius:10px;
                    overflow:hidden;">
            <div style="padding:22px 26px;background:#000034;color:#ffffff;">
                <h2 style="margin:0;font-size:19px;">
                    CCSFP Procurement Reminder
                </h2>
                <p style="margin:7px 0 0;font-size:12px;color:#d7d7e8;">
                    Procurement deadline notification
                </p>
            </div>

            <div style="padding:26px;">
                <p style="margin:0 0 16px;font-size:14px;">
                    This is an automatic reminder regarding an upcoming
                    procurement submission deadline.
                </p>

                <div style="padding:15px;background:#f8f9fb;
                            border-left:4px solid #8B0000;
                            border-radius:5px;">
                    <p style="margin:0 0 7px;font-size:12px;color:#6b7280;">
                        Institutional Event
                    </p>
                    <p style="margin:0 0 16px;font-size:15px;
                              font-weight:bold;">
                        {{ event_title }}
                    </p>

                    <p style="margin:0 0 7px;font-size:12px;color:#6b7280;">
                        Procurement Activity
                    </p>
                    <p style="margin:0 0 16px;font-size:15px;
                              font-weight:bold;">
                        {{ activity_title }}
                    </p>

                    <p style="margin:0 0 7px;font-size:12px;color:#6b7280;">
                        Submission Deadline
                    </p>
                    <p style="margin:0;font-size:14px;font-weight:bold;">
                        {{ deadline_text }}
                    </p>
                </div>

                <p style="margin:20px 0 0;font-size:13px;
                          line-height:1.6;color:#8B0000;font-weight:bold;">
                    {{ reminder_text }}
                </p>

                <p style="margin:20px 0 0;font-size:12px;
                          line-height:1.6;color:#6b7280;">
                    Please coordinate with the concerned department
                    and ensure that the required proposal and supporting
                    documents are submitted on time.
                </p>

                <hr style="margin:24px 0;border:0;
                           border-top:1px solid #e5e7eb;">

                <p style="margin:0;font-size:11px;color:#9ca3af;">
                    This is an automatically generated email from the
                    CCSFP Integrated Property Management System.
                    Please do not reply to this message.
                </p>
            </div>
        </div>
    </body>
    </html>
    """

    try:
        html = render_template_string(
            html_template,
            event_title=event_title,
            activity_title=activity_title,
            deadline_text=deadline_text,
            reminder_text=reminder_text
        )

        return _send_email(
            recipient_email,
            f"Procurement Deadline Reminder: {activity_title}",
            html
        )

    except Exception:
        log.exception("Procurement reminder email rendering failed.")
        return EmailResult(
            False,
            "Email delivery failed. Check the server configuration."
        )


def send_contact_change_otp(user, to_email, code):
    """The code that confirms a new email address; sent to that address, not the one on file."""
    return _send(
        to_email,
        "Verify your new CCSFP email address",
        "emails/otp.html",
        user=user,
        code=code,
        purpose_label="Email change verification",
        expiry=current_app.config["OTP_EXPIRY_MINUTES"],
    )


def send_account_notice(user, to_email, subject, message):
    """A plain account-change notice (what changed, and what to do if it was not you)."""
    return _send(to_email, subject, "emails/account_notice.html", user=user, message=message)


def send_test_email(to_email):
    """A test from System Health, sent the same way as every other email."""
    return _send(to_email, "CCSFP test email", "emails/service_test.html")
