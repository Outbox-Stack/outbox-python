"""Outbox Stack email and WhatsApp SDK for Python."""

from .client import VERSION, DeliveryProblem, MessageDetail, MessageEvent, Outbox, Stream, Suppression, SuppressionReason
from .errors import OutboxApiError, OutboxConnectionError, OutboxError, WebhookVerificationError
from .webhooks import (
    ContactEventData,
    MessageEventData,
    WebhookEvent,
    WhatsAppConnectionCreatedData,
    WhatsAppConnectionDeletedData,
    WhatsAppMessageEchoData,
    WhatsAppMessageReceivedData,
    WhatsAppMessageStatusData,
    verify_webhook,
)
from .whatsapp import (
    WhatsApp,
    WhatsAppButtonsReply,
    WhatsAppConnectInput,
    WhatsAppConnection,
    WhatsAppCreatedTemplate,
    WhatsAppDisconnectResult,
    WhatsAppListReply,
    WhatsAppListRow,
    WhatsAppListSection,
    WhatsAppLocation,
    WhatsAppMessageRecord,
    WhatsAppMessageStatus,
    WhatsAppOnboardingLink,
    WhatsAppOnboardingLinkOptions,
    WhatsAppReply,
    WhatsAppReplyButton,
    WhatsAppReplyList,
    WhatsAppSendResult,
    WhatsAppTemplate,
    WhatsAppTemplateButton,
    WhatsAppTemplateCategory,
    WhatsAppTemplateHeader,
    WhatsAppTemplateInput,
    WhatsAppTemplateMessage,
    WhatsAppTemplatePage,
    WhatsAppTextReply,
)

__version__ = VERSION
__all__ = [
    "Outbox", "OutboxError", "OutboxApiError", "OutboxConnectionError", "WebhookVerificationError", "verify_webhook",
    "WebhookEvent", "MessageEventData", "ContactEventData", "MessageDetail", "MessageEvent", "DeliveryProblem",
    "Stream", "Suppression", "SuppressionReason", "VERSION",
    "WhatsApp", "WhatsAppButtonsReply", "WhatsAppConnectInput", "WhatsAppConnection", "WhatsAppCreatedTemplate",
    "WhatsAppDisconnectResult", "WhatsAppListReply", "WhatsAppListRow", "WhatsAppListSection", "WhatsAppLocation",
    "WhatsAppMessageRecord", "WhatsAppMessageStatus", "WhatsAppOnboardingLink", "WhatsAppOnboardingLinkOptions",
    "WhatsAppReply", "WhatsAppReplyButton", "WhatsAppReplyList", "WhatsAppSendResult", "WhatsAppTemplate",
    "WhatsAppTemplateButton", "WhatsAppTemplateCategory", "WhatsAppTemplateHeader", "WhatsAppTemplateInput",
    "WhatsAppTemplateMessage", "WhatsAppTemplatePage", "WhatsAppTextReply",
    "WhatsAppMessageReceivedData", "WhatsAppMessageStatusData", "WhatsAppMessageEchoData",
    "WhatsAppConnectionCreatedData", "WhatsAppConnectionDeletedData",
]
