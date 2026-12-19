from __future__ import annotations

import re
import uuid
from typing import Any, Callable, Dict, Iterator, List, Literal, Optional, TypedDict, Union

from ._util import _query
from .errors import OutboxError

_PHONE_NUMBER_ID = re.compile(r"^[0-9]{5,30}$")

WhatsAppMessageStatus = Literal["sending", "accepted", "sent", "delivered", "read", "failed", "unknown"]
WhatsAppTemplateCategory = Literal["UTILITY", "MARKETING", "AUTHENTICATION"]


class WhatsAppConnection(TypedDict, total=False):
    """``externalRef``, ``label`` and ``coexistence`` may be absent."""

    wabaId: str
    phoneNumberId: str
    displayPhoneNumber: str
    externalRef: str
    label: str
    coexistence: bool


class WhatsAppLocation(TypedDict, total=False):
    """``latitude`` and ``longitude`` are required."""

    latitude: float
    longitude: float
    name: str
    address: str


class _TemplateMessageRequired(TypedDict):
    to: str
    templateName: str
    language: str
    optInConfirmed: Literal[True]


class WhatsAppTemplateMessage(_TemplateMessageRequired, total=False):
    """``to`` is digits in international format without ``+``. ``optInConfirmed`` must be True: it records that the
    recipient agreed to receive WhatsApp messages from you. ``parameters`` fill the body's {{1}}, {{2}}... (up to 10),
    ``code`` is for AUTHENTICATION templates, ``location`` for templates with a location header and ``buttonParams``
    (up to 2) for URL button suffixes.
    """

    parameters: List[str]
    code: str
    phoneNumberId: str
    location: WhatsAppLocation
    buttonParams: List[str]


class WhatsAppReplyButton(TypedDict):
    id: str
    title: str


class _ListRowRequired(TypedDict):
    id: str
    title: str


class WhatsAppListRow(_ListRowRequired, total=False):
    description: str


class _ListSectionRequired(TypedDict):
    rows: List[WhatsAppListRow]


class WhatsAppListSection(_ListSectionRequired, total=False):
    title: str


class WhatsAppReplyList(TypedDict):
    buttonText: str
    sections: List[WhatsAppListSection]


class _ReplyRequired(TypedDict):
    to: str
    text: str


class _ReplyCommon(_ReplyRequired, total=False):
    replyTo: str
    header: str
    footer: str
    phoneNumberId: str


class WhatsAppTextReply(_ReplyCommon):
    pass


class WhatsAppButtonsReply(_ReplyCommon):
    buttons: List[WhatsAppReplyButton]


class WhatsAppListReply(_ReplyCommon):
    list: WhatsAppReplyList


#: At most one of ``buttons`` or ``list``. With either, ``text`` is limited to 1024 characters (4096 otherwise).
WhatsAppReply = Union[WhatsAppTextReply, WhatsAppButtonsReply, WhatsAppListReply]


class _SendResultRequired(TypedDict):
    id: str
    status: str


class WhatsAppSendResult(_SendResultRequired, total=False):
    """``providerId`` is absent when the idempotency key matched an earlier send."""

    providerId: str


class WhatsAppMessageRecord(TypedDict):
    id: str
    phone_number_id: str
    #: ``interactive`` is a reply with buttons or a list.
    kind: Literal["template", "text", "interactive"]
    recipient: str
    template_name: str
    language: str
    provider_id: Optional[str]
    status: WhatsAppMessageStatus
    error_code: Optional[str]
    created_at: str


class WhatsAppTemplateHeader(TypedDict):
    type: Literal["location"]


class _TemplateButtonRequired(TypedDict):
    type: Literal["url"]
    text: str
    url: str


class WhatsAppTemplateButton(_TemplateButtonRequired, total=False):
    #: A sample value for a URL ending in ``{{1}}``. Required for such a URL.
    example: str


class _TemplateInputRequired(TypedDict):
    name: str
    language: str
    category: WhatsAppTemplateCategory


class WhatsAppTemplateInput(_TemplateInputRequired, total=False):
    body: str
    #: One sample value per body variable, in order. Required when the body has variables.
    examples: List[str]
    header: WhatsAppTemplateHeader
    buttons: List[WhatsAppTemplateButton]
    securityRecommendation: bool
    expiryMinutes: int


class WhatsAppTemplate(TypedDict):
    id: str
    name: str
    #: APPROVED, PENDING, REJECTED, PAUSED or DISABLED; Meta may add others.
    status: str
    category: WhatsAppTemplateCategory
    language: str
    components: List[Dict[str, Any]]


class WhatsAppTemplatePage(TypedDict):
    templates: List[WhatsAppTemplate]
    #: Pass as ``after``; None on the last page.
    next: Optional[str]


class WhatsAppCreatedTemplate(TypedDict, total=False):
    """Meta's answer, as sent. Other keys may be present."""

    id: str
    status: str
    category: str


class _ConnectInputRequired(TypedDict):
    wabaId: str
    phoneNumberId: str
    accessToken: str


class WhatsAppConnectInput(_ConnectInputRequired, total=False):
    externalRef: str
    label: str


class WhatsAppOnboardingLinkOptions(TypedDict, total=False):
    """``externalRef`` and ``label`` are up to 128 characters; ``expiresInMinutes`` is 5 to 1440 (default 60)."""

    externalRef: str
    label: str
    redirectUrl: str
    coexistence: bool
    expiresInMinutes: int


class WhatsAppOnboardingLink(TypedDict):
    token: str
    url: str
    expiresAt: str


class WhatsAppDisconnectResult(TypedDict):
    ok: Literal[True]
    disconnected: Literal[True]
    phoneNumberId: str


class WhatsApp:
    """WhatsApp Business messaging, at ``outbox.whatsapp``. Same auth, timeouts, retries and errors as the email client.

    Every method that takes ``phone_number_id`` picks which connected number to use. Leave it out when only one number
    is connected; with several, the API answers 400 until you choose one.
    """

    def __init__(self, request: Callable[..., Any]) -> None:
        self._request = request

    def send_template(self, message: WhatsAppTemplateMessage, *, idempotency_key: Optional[str] = None) -> WhatsAppSendResult:
        """Sends an approved template. Works outside the 24-hour window, so it is how you start a conversation.

        Requires ``optInConfirmed: True`` in ``message``: the recipient must have agreed to receive WhatsApp from you.
        Raises OutboxApiError with code ``recipient_opted_out`` for someone who replied STOP.

        Accepted is not delivered: track it with list_messages() or the ``whatsapp.message.status`` webhook.
        A retry with the same key never sends twice. The key is generated when you don't pass one (8-128 characters),
        and is on ``idempotency_key`` of any error raised.
        """
        return self._send("/v1/whatsapp/messages", message, idempotency_key)

    def send_reply(self, reply: WhatsAppReply, *, idempotency_key: Optional[str] = None) -> WhatsAppSendResult:
        """Sends free-form text, quick-reply buttons (1-3) or a list menu. Only works within 24 hours of the person's last message to you.

        Answer with ``replyTo`` set to the ``message_id`` of the inbound ``whatsapp.message.received`` event to quote it.
        Idempotency works as in send_template().
        """
        return self._send("/v1/whatsapp/replies", reply, idempotency_key)

    def list_messages(self, *, phone_number_id: Optional[str] = None) -> List[WhatsAppMessageRecord]:
        """The latest messages sent from the number, newest first."""
        return self._request("GET", "/v1/whatsapp/messages" + _query({"phoneNumberId": phone_number_id}), retryable=True)["messages"]

    def list_connections(self) -> List[WhatsAppConnection]:
        return self._request("GET", "/v1/whatsapp/connections", retryable=True)["connections"]

    def get_connection(self, *, phone_number_id: Optional[str] = None) -> Optional[WhatsAppConnection]:
        """The connected number, or None when there isn't one."""
        return self._request("GET", "/v1/whatsapp/connection" + _query({"phoneNumberId": phone_number_id}), retryable=True).get("connection")

    def connect(self, input: WhatsAppConnectInput) -> Dict[str, Any]:
        """Connects a number you already hold a Meta system-user token for. Most partners should use
        create_onboarding_link() instead, so each customer connects their own number with their own Meta account.
        """
        return self._request("PUT", "/v1/whatsapp/connection", body=input, retryable=True)

    def disconnect(self, phone_number_id: str) -> WhatsAppDisconnectResult:
        """Removes a connected number.

        Not retried automatically: a retry after a lost response would report ``not_found`` for a number that was removed.
        """
        if not isinstance(phone_number_id, str) or not _PHONE_NUMBER_ID.match(phone_number_id):
            raise OutboxError("phone_number_id must be 5-30 digits")
        return self._request("DELETE", "/v1/whatsapp/connections/" + phone_number_id, retryable=False)

    def create_onboarding_link(self, options: Optional[WhatsAppOnboardingLinkOptions] = None) -> WhatsAppOnboardingLink:
        """A link to send your customer so they connect their own number with their own Meta account.

        Pass your own id for them as ``externalRef``: the ``whatsapp.connection.created`` webhook carries it back.
        """
        return self._request("POST", "/v1/whatsapp/onboarding-links", body=dict(options or {}), retryable=True)

    def create_template(self, template: WhatsAppTemplateInput, *, phone_number_id: Optional[str] = None) -> WhatsAppCreatedTemplate:
        """Submits a template to Meta for review. It can be sent once its status is APPROVED.

        Not retried automatically: Meta may create it twice or report a duplicate name.
        """
        return self._request("POST", "/v1/whatsapp/templates" + _query({"phoneNumberId": phone_number_id}), body=template, retryable=False)

    def list_templates_page(self, *, phone_number_id: Optional[str] = None, after: Optional[str] = None) -> WhatsAppTemplatePage:
        """One page: ``{"templates": [...], "next": ...}``. Pass ``next`` back as ``after`` until it's None."""
        data = self._request("GET", "/v1/whatsapp/templates" + _query({"phoneNumberId": phone_number_id, "after": after}), retryable=True)
        return {"templates": data.get("templates") or [], "next": data.get("nextCursor") or None}

    def list_templates(self, **options: Any) -> List[WhatsAppTemplate]:
        """The first page of templates. For all of them use iter_templates()."""
        return self.list_templates_page(**options)["templates"]

    def iter_templates(self, *, after: Optional[str] = None, **options: Any) -> Iterator[WhatsAppTemplate]:
        """Every template, fetched a page at a time."""
        while True:
            page = self.list_templates_page(after=after, **options)
            yield from page["templates"]
            after = page["next"]
            if not after:
                return

    def _send(self, path: str, message: Any, idempotency_key: Optional[str]) -> WhatsAppSendResult:
        key = idempotency_key or message.get("idempotencyKey") or str(uuid.uuid4())
        if not isinstance(key, str) or not 8 <= len(key) <= 128:
            raise OutboxError("idempotency_key must contain 8-128 characters")
        try:
            return self._request("POST", path, body={**message, "idempotencyKey": key}, retryable=True)
        except OutboxError as error:
            error.idempotency_key = key
            raise
