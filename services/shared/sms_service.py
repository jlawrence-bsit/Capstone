"""SMS delivery for registration OTPs and account notifications.

Design rules:
  * No commercial provider is assumed. A gateway is connected by writing one provider class
    (see "Connecting a real provider" below); nothing in the registration flow changes.
  * The only built-in provider is `mock`, which never contacts a network and is usable ONLY when
    APP_ENV=development. A mock delivery is reported as such and never counts as a real SMS.
  * When SMS is disabled, unconfigured or unsupported the service reports `unavailable`. It never
    pretends a message was sent, so mobile verification cannot be bypassed.
  * OTP values and credentials are never written to the application log.

Connecting a real provider
--------------------------
1. Subclass `SmsProvider`, set `name` and `required_settings`, and implement `send()` so it returns
   an `SmsResult` built from the gateway's actual response (status "sent" or "failed").
2. Register it:  `register_provider(MyGatewayProvider)`  (for example at the bottom of this file).
3. Set SMS_ENABLED=True, SMS_PROVIDER=<name> and the SMS_* values in .env.
"""
import json
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from flask import current_app

from database.connection import db
from database.models import Notification, utcnow

STATUS_SENT = "sent"
STATUS_MOCK = "mock"
STATUS_FAILED = "failed"
STATUS_UNAVAILABLE = "unavailable"
DEV_OUTBOX_LIMIT = 25


@dataclass
class SmsResult:
    status: str
    message: str
    provider_message_id: str | None = None

    @property
    def accepted(self):
        """True when a gateway (or the development mock) accepted the message."""
        return self.status in (STATUS_SENT, STATUS_MOCK)

    @property
    def is_mock(self):
        return self.status == STATUS_MOCK

    @property
    def is_real(self):
        return self.status == STATUS_SENT


class SmsProvider(ABC):
    name = ""
    required_settings = ()

    def configured(self, config):
        return all(config.get(key) for key in self.required_settings)

    @abstractmethod
    def send(self, to, message, config):
        """Deliver `message` to `to` (+639XXXXXXXXX) and return an SmsResult."""


class MockSmsProvider(SmsProvider):
    """Development only: stores the message in a local file instead of sending it."""

    name = "mock"

    def send(self, to, message, config):
        folder = Path(current_app.instance_path)
        folder.mkdir(parents=True, exist_ok=True)
        entry = {"time": datetime.now(timezone.utc).isoformat(), "to": to, "message": message}

        with open(folder / "dev_sms_outbox.jsonl", "a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry) + "\n")

        return SmsResult(STATUS_MOCK, "Message stored in the development outbox (not a real SMS).", f"mock:{entry['time']}")


class TextBeeProvider(SmsProvider):
    """TextBee (textbee.dev): messages are sent by an Android phone registered in your TextBee account.

    POST {SMS_API_BASE_URL}/api/v1/gateway/send-sms  with the `x-api-key` header and the JSON body
    {"recipients": [...], "message": "...", "deviceId": "..."}  (deviceId optional: your default
    device is used). A 200 response means TextBee queued the message for the phone; it is not a
    delivery receipt. The batch id is stored as the provider message id.
    Settings: SMS_API_KEY (required), SMS_API_BASE_URL (default https://api.textbee.dev),
    SMS_DEVICE_ID (optional, a specific phone)."""

    name = "textbee"
    required_settings = ("SMS_API_KEY",)
    default_base_url = "https://api.textbee.dev"
    timeout_seconds = 15

    def send(self, to, message, config):
        import requests

        base = (config.get("SMS_API_BASE_URL") or self.default_base_url).rstrip("/")
        payload = {"recipients": [to], "message": message}

        if config.get("SMS_DEVICE_ID"):
            payload["deviceId"] = config["SMS_DEVICE_ID"]

        try:
            response = requests.post(
                f"{base}/api/v1/gateway/send-sms",
                json=payload,
                headers={"x-api-key": config["SMS_API_KEY"], "Content-Type": "application/json"},
                timeout=self.timeout_seconds,
            )
        except requests.RequestException:
            return SmsResult(STATUS_FAILED, "The SMS gateway could not be reached.")

        if response.status_code == 401:
            return SmsResult(STATUS_FAILED, "The SMS gateway rejected the API key.")
        if response.status_code == 429:
            return SmsResult(STATUS_FAILED, "The SMS gateway's sending limit has been reached.")
        if response.status_code >= 400:
            return SmsResult(STATUS_FAILED, f"The SMS gateway refused the message (HTTP {response.status_code}).")

        try:
            data = (response.json() or {}).get("data") or {}
        except ValueError:
            return SmsResult(STATUS_FAILED, "The SMS gateway returned an unreadable response.")

        if not data.get("success"):
            return SmsResult(STATUS_FAILED, "The SMS gateway did not accept the message.")

        return SmsResult(STATUS_SENT, "Message queued with the SMS gateway.", data.get("smsBatchId"))


PROVIDERS = {}


def register_provider(provider_class):
    PROVIDERS[provider_class.name] = provider_class
    return provider_class


register_provider(MockSmsProvider)
register_provider(TextBeeProvider)


def is_development():
    return current_app.config.get("APP_ENV") == "development"


def availability():
    """(available, reason). `reason` explains why SMS cannot be used, for logs and screens."""
    config = current_app.config

    if not config.get("SMS_ENABLED"):
        return False, "SMS delivery is not enabled."

    name = config.get("SMS_PROVIDER") or ""

    if not name:
        return False, "No SMS provider is configured."

    if name == MockSmsProvider.name and not is_development():
        return False, "The mock SMS provider is restricted to development environments."

    provider_class = PROVIDERS.get(name)

    if provider_class is None:
        return False, f"SMS provider '{name}' is not supported by this installation."

    if not provider_class().configured(config):
        return False, "The SMS provider is missing required settings."

    return True, ""


def is_available():
    return availability()[0]


def mask_phone(number):
    """+639171234567 -> +63 9•• ••• •567"""
    digits = (number or "").strip()

    if not digits.startswith("+639") or len(digits) != 13:
        return "your mobile number"

    return f"+63 9•• ••• •{digits[-3:]}"


def send_sms(to, message, *, purpose):
    """Send one message. Never raises; the log records purpose, masked number and outcome only."""
    available, reason = availability()

    if not available:
        current_app.logger.warning("SMS not sent (%s): %s", purpose, reason)
        return SmsResult(STATUS_UNAVAILABLE, reason)

    provider = PROVIDERS[current_app.config["SMS_PROVIDER"]]()

    try:
        result = provider.send(to, message, current_app.config)
    except Exception:  # noqa: BLE001 - a provider fault must not break the registration flow
        current_app.logger.exception("SMS provider error (%s) for %s", purpose, mask_phone(to))
        return SmsResult(STATUS_FAILED, "The SMS provider could not be reached.")

    current_app.logger.info("SMS %s (%s) to %s via %s", result.status, purpose, mask_phone(to), provider.name)
    return result


def send_otp(to, code, minutes):
    return send_sms(
        to,
        f"CCSFP: Your verification code is {code}. It expires in {minutes} minutes. Do not share this code with anyone.",
        purpose="registration-otp",
    )


def send_test(to):
    """A test from System Health, sent the same way as every other text message."""
    return send_sms(to, "CCSFP: This is a test message from System Health. The SMS service is working. No action is needed.",
                    purpose="service-test")


def notify_user(user, trigger, title, message):
    """Text a user who has a mobile number and record the attempt in notifications. Best effort.

    Returns the SmsResult, or None when the user has no mobile number or SMS is unavailable
    (nothing is recorded for messages that could not be attempted)."""
    if not user.phone_number or not is_available():
        return None

    result = send_sms(user.phone_number, message, purpose=trigger.lower())
    now = utcnow()
    db.session.add(Notification(
        recipient_user_id=user.id,
        channel="SMS",
        event_trigger=trigger[:100],
        reference_type="USER",
        reference_id=user.id,
        title=title[:200],
        message=message,
        delivery_status="SENT" if result.accepted else "FAILED",
        sent_at=now if result.accepted else None,
        error_message=result.message if (result.is_mock or not result.accepted) else None,
        attempt_count=1,
        last_attempt_at=now,
        provider_message_id=result.provider_message_id,
    ))
    return result


def read_dev_outbox():
    """Latest development messages (newest first). Empty outside development."""
    if not is_development():
        return []

    path = Path(current_app.instance_path) / "dev_sms_outbox.jsonl"

    if not path.is_file():
        return []

    lines = path.read_text(encoding="utf-8").splitlines()[-DEV_OUTBOX_LIMIT:]
    return [json.loads(line) for line in reversed(lines) if line.strip()]
