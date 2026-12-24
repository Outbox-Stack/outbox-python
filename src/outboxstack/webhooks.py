from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import time
from typing import Any, Dict, List, Literal, Mapping, Optional, TypedDict, Union

from .errors import WebhookVerificationError


class MessageEventData(TypedDict, total=False):
    """The `data` of a message.* event. Only the first six keys are always present."""

    message_id: str
    to: str
    subject: str
    stream: Literal["transactional", "marketing"]
    campaign_id: Optional[str]
    metadata: Optional[Dict[str, str]]
    provider_message_id: str
    recipients: List[str]
    occurred_at: str
    bounce_type: Optional[Literal["hard", "soft"]]
    bounce_subtype: Optional[str]
    diagnostic: Optional[str]
    reason: str
    description: str
    soft_bounce_count: Optional[int]
    suppressed: bool
    test: bool


class ContactEventData(TypedDict, total=False):
    contact_id: str
    email: str
    list_id: str


class EmailAddress(TypedDict):
    address: str
    name: str


class EmailHeader(TypedDict):
    name: str
    value: str


class _EmailAutoReplyBase(TypedDict):
    detected: bool


class EmailAutoReply(_EmailAutoReplyBase, total=False):
    """`reason` is present only when `detected` is True."""

    reason: Literal["auto_submitted", "x_autoreply", "ms_auto_response", "precedence", "bounce", "mailing_list"]


class EmailVerdicts(TypedDict):
    """SES checks: PASS, FAIL, GRAY or PROCESSING_FAILED; "" or None when there is none."""

    spam: Optional[str]
    virus: Optional[str]
    spf: Optional[str]
    dkim: Optional[str]
    dmarc: Optional[str]


class EmailAttachment(TypedDict):
    """Metadata only. Attachment contents are never forwarded."""

    filename: str
    content_type: str
    size: int


#: The `data` of email.received: mail arrived on one of your receiving hostnames. `to` holds only the
#: recipients on that hostname. `text` and `html` are cut at 256 KB (`truncated`); `html` is unsanitized.
#: Built with the functional syntax because the `from` key is a Python keyword.
EmailReceivedData = TypedDict(
    "EmailReceivedData",
    {
        "inbound_id": str,
        "received_at": str,
        "from": EmailAddress,
        "to": List[str],
        "cc": List[str],
        "reply_to": List[str],
        "subject": str,
        "text": str,
        "html": str,
        "headers": List[EmailHeader],
        "header_message_id": str,
        "in_reply_to": str,
        "references": List[str],
        "auto_reply": EmailAutoReply,
        "verdicts": EmailVerdicts,
        "attachments": List[EmailAttachment],
        "truncated": bool,
    },
)


#: The `data` of whatsapp.message.received: someone messaged a connected number.
#: `type` is text, button, interactive, image, document, audio, video and so on. `timestamp` is unix seconds as a
#: string. `reply_id` is the id of the message they replied to, "" if none. `interactive_*` appear when they tapped a
#: button or list row; `media_id`, `mime_type`, `caption` and `filename` when they sent media.
#: Built with the functional syntax because the `from` key is a Python keyword.
WhatsAppMessageReceivedData = TypedDict(
    "WhatsAppMessageReceivedData",
    {
        "message_id": str,
        "from": str,
        "profile_name": str,
        "type": str,
        "text": str,
        "reply_id": str,
        "timestamp": str,
        "phone_number_id": str,
        "waba_id": str,
        "external_ref": str,
        "interactive_type": Literal["button_reply", "list_reply"],
        "interactive_id": str,
        "interactive_description": str,
        "media_id": str,
        "mime_type": str,
        "caption": str,
        "filename": str,
    },
    total=False,
)


class WhatsAppMessageStatusData(TypedDict, total=False):
    """The `data` of whatsapp.message.status. `message_id` is Meta's id and matches `providerId` from a send.
    `status` is sent, delivered, read or failed; `error_code` is "" when there is none."""

    message_id: str
    status: Literal["sent", "delivered", "read", "failed"]
    error_code: str
    waba_id: str
    phone_number_id: str
    recipient: str
    timestamp: str
    external_ref: str


#: The `data` of whatsapp.message.echo: the business replied from the WhatsApp Business app on a coexistence number.
WhatsAppMessageEchoData = TypedDict(
    "WhatsAppMessageEchoData",
    {
        "message_id": str,
        "from": str,
        "to": str,
        "type": str,
        "text": str,
        "timestamp": str,
        "phone_number_id": str,
        "waba_id": str,
        "external_ref": str,
        "media_id": str,
        "mime_type": str,
        "caption": str,
        "filename": str,
    },
    total=False,
)


class WhatsAppConnectionCreatedData(TypedDict):
    waba_id: str
    phone_number_id: str
    display_phone_number: str
    external_ref: str
    label: str
    coexistence: bool


class WhatsAppConnectionDeletedData(TypedDict):
    waba_id: str
    phone_number_id: str
    external_ref: str


class WebhookEvent(TypedDict):
    """`type` is a message.*, contact.*, email.received or whatsapp.* event; `data` matches it.

    The WhatsApp types are whatsapp.message.received, whatsapp.message.status, whatsapp.message.echo,
    whatsapp.connection.created and whatsapp.connection.deleted.
    """

    type: str
    created_at: str
    data: Union[
        MessageEventData,
        ContactEventData,
        EmailReceivedData,
        WhatsAppMessageReceivedData,
        WhatsAppMessageStatusData,
        WhatsAppMessageEchoData,
        WhatsAppConnectionCreatedData,
        WhatsAppConnectionDeletedData,
    ]


def _header(headers: Mapping[str, Any], name: str) -> Optional[str]:
    for key, value in headers.items():
        if key.lower() == name:
            if isinstance(value, (list, tuple)):
                return value[0] if value else None
            return value
    return None


def verify_webhook(
    payload: Union[bytes, str],
    headers: Mapping[str, Any],
    secret: str,
    *,
    tolerance_seconds: int = 300,
    now: Optional[float] = None,
) -> WebhookEvent:
    """Verifies a signed webhook (Standard Webhooks) and returns the parsed event.

    message.bounced is a final hard bounce. message.deferred is a soft bounce or delivery delay and is not
    final: `data["bounce_type"]` is "soft" for a soft bounce and None for a delay. message.suppressed was
    never sent: `data["reason"]` is a suppression reason or "known_dead_address", and `data["description"]`
    says why in plain words.
    Pass the raw request body exactly as received, not re-serialised JSON, and the request headers.
    Raises WebhookVerificationError on a bad signature or a timestamp outside the tolerance (default 5 minutes).
    """
    message_id = _header(headers, "webhook-id")
    timestamp = _header(headers, "webhook-timestamp")
    signatures = _header(headers, "webhook-signature")
    if not message_id or not timestamp or not signatures:
        raise WebhookVerificationError("Missing webhook-id, webhook-timestamp or webhook-signature header")
    try:
        sent_at = int(timestamp)
    except ValueError:
        raise WebhookVerificationError("Webhook timestamp is outside the allowed tolerance") from None
    if abs((time.time() if now is None else now) - sent_at) > tolerance_seconds:
        raise WebhookVerificationError("Webhook timestamp is outside the allowed tolerance")
    try:
        key = base64.b64decode(secret.removeprefix("whsec_"), validate=True)
    except (binascii.Error, ValueError):
        raise WebhookVerificationError("Webhook secret is not valid base64") from None
    body = payload.encode("utf-8") if isinstance(payload, str) else bytes(payload)
    expected = hmac.new(key, f"{message_id}.{timestamp}.".encode("utf-8") + body, hashlib.sha256).digest()
    for candidate in signatures.split(" "):
        version, _, encoded = candidate.partition(",")
        if version != "v1" or not encoded:
            continue
        try:
            signature = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError):
            continue
        if hmac.compare_digest(signature, expected):
            return json.loads(body.decode("utf-8"))
    raise WebhookVerificationError("No matching webhook signature")
