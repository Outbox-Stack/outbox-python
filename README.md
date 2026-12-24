# outboxstack

Python client for [Outbox Stack](https://outboxstack.app) email and WhatsApp. Python 3.9+, no dependencies.

```sh
pip install outboxstack
```

Create a **Sending only** API key under Developers in the dashboard and set it as `OUTBOX_API_KEY`. For tests and staging, create a **Test** key instead: it checks every message but delivers nothing.

## Send

```python
from outboxstack import Outbox

outbox = Outbox()  # reads OUTBOX_API_KEY; base URL defaults to https://outboxstack.app

result = outbox.send({
    "from": "billing@your-verified-domain.com",
    "fromName": "Your app",
    "to": "Ada Obi <ada@example.com>",   # or a list
    "replyTo": "support@your-verified-domain.com",
    "subject": "Your invoice",
    "html": "<p>Invoice attached.</p>",
    "attachments": [{"filename": "invoice.pdf", "content": pdf_bytes}],
    "metadata": {"invoice_id": "inv_123"},
}, idempotency_key=f"invoice:{invoice.id}")

result["id"]          # the first recipient's message id
result["recipients"]  # one entry per recipient when there's more than one
```

Fields use the [API's names](https://outboxstack.app/openapi.json): `to`, `cc`, `bcc` (a string or a list, 50 recipients in total), `fromName`, `toName`, `replyTo`, `subject`, `html`, `text`, `template` with `data`, `headers` (20), `metadata` (10 strings) and `attachments` (10 files, 10 MB). Attachment `content` can be raw `bytes`; the client encodes it.

`send()` returns once the message is queued, not delivered. Each recipient becomes its own message with its own id, status and bounce tracking.

Every send carries an idempotency key, generated when you don't pass one, so an automatic retry never sends twice. Pass your own to stay safe across process restarts too.

Also: `send_batch(messages)` (1–100 messages, each may carry `idempotencyKey`) and `get_message(id)`.

## Find messages

```python
recent = outbox.list_messages(status="bounced", stream="marketing", limit=100)   # newest 100

for m in outbox.iter_messages(status="bounced", to="@example.com"):
    print(m["id"], m["to_email"], m["created_at"])          # every match, a page at a time
```

To page by hand, call `list_messages_page()` and pass its `next` back as `after` until it's `None`.

`get_message(id)` returns the message with its `events`. When the latest feedback was a bounce, delay or skip, `problem` explains it in plain words (`code`, `title`, `detail`, `action`).

## Cancel, suppress

```python
from outboxstack import OutboxApiError

try:
    outbox.cancel_message(message_id)
except OutboxApiError as e:
    if e.code != "not_cancellable":   # it already started sending
        raise

outbox.add_suppression("ada@example.com")       # needs a full-access key
outbox.remove_suppression("ada@example.com")    # manual and unverified suppressions only
for s in outbox.iter_suppressions():
    print(s["email"], s["reason"])
```

An `unverified` suppression means Amazon's pre-send check judged the address very unlikely to exist. Removing it also skips that check for the address from then on.

## WhatsApp

WhatsApp lives under `outbox.whatsapp`. It uses the same API key, retries and errors as email.

**Send a template.** Templates are the only way to start a conversation. `optInConfirmed` must be `True`: you confirm the person agreed to get WhatsApp messages from you.

```python
result = outbox.whatsapp.send_template({
    "to": "2348012345678",            # digits, international format, no +
    "templateName": "order_update",
    "language": "en_US",
    "optInConfirmed": True,
    "parameters": ["Ada", "#1042"],   # fill {{1}}, {{2}} in the body
}, idempotency_key=f"order-update:{order.id}")

result["id"]  # track it with list_messages() or the whatsapp.message.status webhook
```

The key goes in the request body, is 8-128 characters, and is generated when you don't pass one. A retry with the same key never sends twice. If the person replied STOP, the call raises `OutboxApiError` with `code == "recipient_opted_out"`.

**Reply with buttons.** Free-form replies only work within 24 hours of the person's last message to you. Set `replyTo` to the `message_id` from the `whatsapp.message.received` event to quote it.

```python
outbox.whatsapp.send_reply({
    "to": event["data"]["from"],
    "replyTo": event["data"]["message_id"],
    "text": "Was your order delivered?",
    "buttons": [{"id": "yes", "title": "Yes"}, {"id": "no", "title": "No"}],   # 1-3 buttons, or "list" for a menu
})
```

**Connect a customer's number.** If you run WhatsApp for many businesses, create an onboarding link per customer and send them the `url`. They connect their own number with their own Meta account.

```python
link = outbox.whatsapp.create_onboarding_link({"externalRef": "customer_42", "label": "Acme Foods"})
send_to_customer(link["url"])   # expires in 60 minutes by default
```

When they finish, you get a `whatsapp.connection.created` webhook with your `externalRef`:

```python
event = verify_webhook(request.get_data(), request.headers, os.environ["OUTBOX_WEBHOOK_SECRET"])
if event["type"] == "whatsapp.connection.created":
    save_number(event["data"]["external_ref"], event["data"]["phone_number_id"])
```

Use `connect()` only when you already hold a Meta system-user token for the number.

**Pick a number.** With one connected number you can leave `phone_number_id` out. With several, pass it as `phoneNumberId` in the message, or as `phone_number_id=` to the other methods. Without it the API answers 400.

**Templates.**

```python
for t in outbox.whatsapp.iter_templates():
    print(t["name"], t["language"], t["status"])    # send only APPROVED ones

outbox.whatsapp.create_template({"name": "order_update", "language": "en_US", "category": "UTILITY", "body": "Hi {{1}}, order {{2}} shipped.", "examples": ["Ada", "#1042"]})
```

`list_templates_page()` returns `{"templates": [...], "next": ...}`; pass `next` back as `after` until it is `None`. `create_template()` and `disconnect()` are not retried automatically: a retry could create a duplicate or report `not_found`.

Also: `list_messages()`, `list_connections()`, `get_connection()` and `disconnect(phone_number_id)`.

The WhatsApp webhook events are `whatsapp.message.received`, `whatsapp.message.status`, `whatsapp.message.echo`, `whatsapp.connection.created` and `whatsapp.connection.deleted`. The same `verify_webhook` checks them. The `WhatsApp*Data` types describe each payload.

## Errors

| Exception | When |
| --- | --- |
| `OutboxApiError` | The API refused the request. Branch on `e.code` (`domain_not_verified`, `rate_limited`, `quota_exceeded`, …); quote `e.request_id` to support. |
| `OutboxConnectionError` | No answer after every retry (`e.code` is `timeout` or `connection_error`). The request may have arrived: retry with `e.idempotency_key`. |
| `OutboxError` | Bad input caught before any request, such as an invalid message id. |

Timeouts, connection errors, 408, 429 and 5xx are retried twice with backoff, honouring `Retry-After` (`max_retries=`, `timeout=` seconds per attempt).

## Webhooks

```python
from outboxstack import verify_webhook, WebhookVerificationError

# Flask example: pass the raw body, not re-serialised JSON.
@app.post("/hooks/outbox")
def outbox_hook():
    try:
        event = verify_webhook(request.get_data(), request.headers, os.environ["OUTBOX_WEBHOOK_SECRET"])
    except WebhookVerificationError:
        return "", 400
    if event["type"] == "message.bounced":            # a hard bounce: final
        mark_undeliverable(event["data"]["to"])
    # message.deferred is a soft bounce or delay: not final, so don't give up on the address.
    # message.suppressed was never sent: data["reason"] and data["description"] say why.
    return "", 200
```

`message.bounced` and `message.deferred` carry `bounce_type`, `bounce_subtype`, `diagnostic` and `soft_bounce_count`, and `suppressed` says whether the event added the address to your suppressions. Events from test API keys have `test: True`. The `WebhookEvent` and `MessageEventData` types describe every field.

Events can arrive more than once: deduplicate on the `webhook-id` header. See [the event reference](https://outboxstack.app/docs/#events).

### Incoming email

`email.received` carries the mail that arrived on your receiving hostname. Give each conversation its own reply address (such as `r-abc123@reply.example.com`) and read the token back from `to`:

```python
from typing import cast
from outboxstack import EmailReceivedData, verify_webhook, WebhookVerificationError

@app.post("/hooks/inbound")
def inbound_hook():
    try:
        event = verify_webhook(request.get_data(), request.headers, os.environ["OUTBOX_WEBHOOK_SECRET"])
    except WebhookVerificationError:
        return "", 400
    if event["type"] != "email.received":
        return "", 200
    mail = cast(EmailReceivedData, event["data"])
    # Never answer an auto-reply or a bounce, or two systems can mail each other forever.
    if not mail["auto_reply"]["detected"] and mail["to"]:
        token = mail["to"][0].split("@")[0]
        save_reply(token, mail["from"]["address"], mail["text"])
    return "", 200
```

Anyone can write to your hostname, so check that the token exists. `mail["html"]` is exactly what the sender wrote: sanitize it before you show it. An event can be larger than 512 KB, so raise your framework's request size limit if it is lower.

## Licence

MIT
