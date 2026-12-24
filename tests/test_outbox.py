import base64
import hashlib
import hmac
import json
import unittest

from outboxstack import Outbox, OutboxApiError, OutboxConnectionError, OutboxError, WebhookVerificationError, verify_webhook

import utils.transport
import utils.session
MESSAGE_ID = "550e8400-e29b-41d4-a716-446655440000"


class FakeTransport:
    """Replays queued responses and records every request."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, method, url, headers, body, timeout):
        self.calls.append({"method": method, "url": url, "headers": dict(headers), "body": json.loads(body) if body else None})
        response = self.responses.pop(0)
        if isinstance(response, BaseException):
            raise response
        status, data, headers_out = (response + ({},))[:3] if len(response) == 2 else response
        raw = data if isinstance(data, bytes) else json.dumps(data).encode()
        return status, headers_out, raw


def client(transport, **kwargs):
    return Outbox("mk_test", transport=transport, sleep=lambda s: None, **kwargs)


class SendTests(unittest.TestCase):
    def test_send_sets_headers_and_generated_idempotency_key(self):
        t = FakeTransport((202, {"id": MESSAGE_ID, "status": "queued", "duplicate": False}))
        result = client(t).send({"from": "a@acme.com", "to": "b@example.com", "subject": "Hi", "html": "<p>x</p>"})
        self.assertEqual(result["id"], MESSAGE_ID)
        call = t.calls[0]
        self.assertEqual((call["method"], call["url"]), ("POST", "https://outboxstack.app/v1/messages"))
        self.assertEqual(call["headers"]["Authorization"], "Bearer mk_test")
        self.assertTrue(call["headers"]["User-Agent"].startswith("outbox-python/"))
        self.assertEqual(len(call["headers"]["Idempotency-Key"]), 36)

    def test_retries_server_errors_with_the_same_key_and_honours_retry_after(self):
        delays = []
        t = FakeTransport((503, {"error": "busy"}, {"Retry-After": "2"}), TimeoutError(), (202, {"id": MESSAGE_ID, "status": "queued", "duplicate": False}))
        Outbox("mk_test", transport=t, sleep=delays.append).send({"from": "a@acme.com", "to": "b@example.com", "subject": "Hi", "text": "x"}, idempotency_key="order-1")
        self.assertEqual([c["headers"]["Idempotency-Key"] for c in t.calls], ["order-1"] * 3)
        self.assertEqual(delays[0], 2.0)

    def test_client_errors_are_not_retried_and_carry_code_and_request_id(self):
        t = FakeTransport((422, {"error": "domain is not verified", "code": "domain_not_verified", "request_id": "req_1"}))
        with self.assertRaises(OutboxApiError) as caught:
            client(t).send({"from": "a@acme.com", "to": "b@example.com", "subject": "Hi", "text": "x"})
        e = caught.exception
        self.assertEqual((e.status, e.code, e.request_id, str(e)), (422, "domain_not_verified", "req_1", "domain is not verified"))
        self.assertIsNotNone(e.idempotency_key)
        self.assertEqual(len(t.calls), 1)

    def test_gives_up_with_connection_error_after_retries(self):
        t = FakeTransport(OSError("refused"), OSError("refused"), OSError("refused"))
        with self.assertRaises(OutboxConnectionError) as caught:
            client(t).get_message(MESSAGE_ID)
        self.assertEqual(caught.exception.code, "connection_error")
        self.assertEqual(len(t.calls), 3)

    def test_unreadable_success_body_is_invalid_response(self):
        t = FakeTransport((202, b"not json"))
        with self.assertRaises(OutboxApiError) as caught:
            client(t, max_retries=0).send({"from": "a@acme.com", "to": "b@example.com", "subject": "Hi", "text": "x"})
        self.assertEqual(caught.exception.code, "invalid_response")

    def test_attachment_bytes_are_base64_encoded(self):
        t = FakeTransport((202, {"id": MESSAGE_ID, "status": "queued", "duplicate": False}))
        client(t).send({"from": "a@acme.com", "to": "b@example.com", "subject": "Hi", "text": "x", "attachments": [{"filename": "a.txt", "content": b"hello"}]})
        self.assertEqual(t.calls[0]["body"]["attachments"][0]["content"], base64.b64encode(b"hello").decode())

    def test_batch_is_retried_only_when_every_item_has_a_key(self):
        t = FakeTransport((503, {}), (503, {}))
        with self.assertRaises(OutboxApiError):
            client(t).send_batch([{"from": "a@acme.com", "to": "b@example.com", "subject": "Hi", "text": "x"}])
        self.assertEqual(len(t.calls), 1)
        t = FakeTransport((503, {}), (202, {"accepted": 1, "failed": 0, "results": []}))
        client(t).send_batch([{"from": "a@acme.com", "to": "b@example.com", "subject": "Hi", "text": "x", "idempotencyKey": "k1"}])
        self.assertEqual(len(t.calls), 2)
        with self.assertRaises(OutboxError):
            client(t).send_batch([])


class ReadTests(unittest.TestCase):
    def test_iter_messages_follows_pages(self):
        t = FakeTransport((200, {"messages": [{"id": "1"}, {"id": "2"}], "next": "c1"}), (200, {"messages": [{"id": "3"}], "next": None}))
        ids = [m["id"] for m in client(t).iter_messages(status="bounced", stream="marketing")]
        self.assertEqual(ids, ["1", "2", "3"])
        self.assertEqual(t.calls[0]["url"], "https://outboxstack.app/v1/messages?status=bounced&stream=marketing")
        self.assertEqual(t.calls[1]["url"], "https://outboxstack.app/v1/messages?status=bounced&stream=marketing&after=c1")

    def test_remove_suppression_escapes_the_address_and_is_not_retried(self):
        t = FakeTransport((503, {"error": "busy"}))
        with self.assertRaises(OutboxApiError):
            client(t).remove_suppression("a+b@example.com")
        self.assertEqual(t.calls[0]["url"], "https://outboxstack.app/v1/suppressions/a%2Bb%40example.com")
        self.assertEqual(len(t.calls), 1)

    def test_rejects_bad_ids_and_settings(self):
        with self.assertRaises(OutboxError):
            client(FakeTransport()).get_message("not-a-uuid")
        for bad in ("http://outboxstack.app", "https://outboxstack.app/v1", "https://user:pw@outboxstack.app"):
            with self.assertRaises(OutboxError):
                Outbox("k", base_url=bad)
        Outbox("k", base_url="http://localhost:3000")


class WebhookTests(unittest.TestCase):
    secret = "whsec_" + base64.b64encode(b"0123456789abcdef0123456789abcdef").decode()

    def signed(self, body, timestamp="1700000000", msg_id="msg_1"):
        key = base64.b64decode(self.secret[6:])
        sig = base64.b64encode(hmac.new(key, f"{msg_id}.{timestamp}.".encode() + body, hashlib.sha256).digest()).decode()
        return {"Webhook-Id": msg_id, "Webhook-Timestamp": timestamp, "Webhook-Signature": "v1,bad v1," + sig}

    def test_valid_signature_returns_the_event(self):
        body = b'{"type":"message.bounced","created_at":"2026-10-08T10:00:00Z","data":{"to":"a@b.co","bounce_type":"hard"}}'
        event = verify_webhook(body, self.signed(body), self.secret, now=1700000100)
        self.assertEqual((event["type"], event["data"]["bounce_type"]), ("message.bounced", "hard"))

    def test_deferred_event_carries_the_bounce_detail(self):
        body = b'{"type":"message.deferred","created_at":"2026-10-08T10:00:00Z","data":{"to":"a@b.co","bounce_type":"soft","reason":"soft_bounce","soft_bounce_count":2,"suppressed":false,"test":true}}'
        data = verify_webhook(body, self.signed(body), self.secret, now=1700000100)["data"]
        self.assertEqual((data["bounce_type"], data["reason"], data["soft_bounce_count"], data["suppressed"], data["test"]), ("soft", "soft_bounce", 2, False, True))

    def test_suppressed_event_carries_the_reason(self):
        body = b'{"type":"message.suppressed","created_at":"2026-11-24T10:00:00Z","data":{"to":"a@b.co","reason":"unverified","description":"Not sent."}}'
        event = verify_webhook(body, self.signed(body), self.secret, now=1700000100)
        self.assertEqual((event["type"], event["data"]["reason"], event["data"]["description"]), ("message.suppressed", "unverified", "Not sent."))

    def test_email_received_event_carries_the_mail(self):
        body = rb'{"type":"email.received","created_at":"2026-12-24T10:00:00Z","data":{"inbound_id":"0b7c2f0e-6a57-4a2e-9a43-1d0f1f6f8a11","received_at":"2026-12-24T10:00:00Z","from":{"address":"ada@example.com","name":"Ada"},"to":["r-abc@reply.example.com"],"cc":[],"reply_to":[],"subject":"Re: Invoice 104","text":"Paid today.","html":"","headers":[{"name":"From","value":"Ada \u003cada@example.com\u003e"},{"name":"To","value":"r-abc@reply.example.com"},{"name":"Subject","value":"Re: Invoice 104"},{"name":"Message-Id","value":"\u003cm2@example.com\u003e"},{"name":"In-Reply-To","value":"\u003cm1@example.com\u003e"},{"name":"References","value":"\u003cm1@example.com\u003e"},{"name":"Content-Type","value":"multipart/mixed; boundary=b"}],"header_message_id":"\u003cm2@example.com\u003e","in_reply_to":"\u003cm1@example.com\u003e","references":["\u003cm1@example.com\u003e"],"auto_reply":{"detected":false},"verdicts":{"spam":"PASS","virus":"PASS","spf":"PASS","dkim":"GRAY","dmarc":""},"attachments":[{"filename":"receipt.pdf","content_type":"application/pdf","size":3}],"truncated":false}}'
        event = verify_webhook(body, self.signed(body), self.secret, now=1700000100)
        data = event["data"]
        self.assertEqual(event["type"], "email.received")
        self.assertEqual((data["from"], data["to"], data["auto_reply"], data["header_message_id"]), ({"address": "ada@example.com", "name": "Ada"}, ["r-abc@reply.example.com"], {"detected": False}, "<m2@example.com>"))
        self.assertEqual(data["attachments"], [{"filename": "receipt.pdf", "content_type": "application/pdf", "size": 3}])

    def test_rejects_tampering_old_timestamps_and_missing_headers(self):
        body = b'{"type":"message.sent"}'
        with self.assertRaises(WebhookVerificationError):
            verify_webhook(body + b" ", self.signed(body), self.secret, now=1700000000)
        with self.assertRaises(WebhookVerificationError):
            verify_webhook(body, self.signed(body), self.secret, now=1700000000 + 301)
        with self.assertRaises(WebhookVerificationError):
            verify_webhook(body, {}, self.secret)


SENT = {"id": "wa_1", "status": "accepted", "providerId": "wamid.1"}
TEMPLATE = {"to": "2348012345678", "templateName": "order_update", "language": "en_US", "optInConfirmed": True, "parameters": ["Ada"]}


class WhatsAppTests(unittest.TestCase):
    def test_send_template_puts_a_generated_key_in_the_body_and_retries_with_the_same_key(self):
        t = FakeTransport((503, {"error": "busy"}), (202, SENT))
        result = client(t).whatsapp.send_template(TEMPLATE)
        self.assertEqual(result, SENT)
        self.assertEqual(len(t.calls), 2)
        first, second = t.calls
        self.assertEqual((first["method"], first["url"]), ("POST", "https://outboxstack.app/v1/whatsapp/messages"))
        key = first["body"]["idempotencyKey"]
        self.assertEqual(len(key), 36)
        self.assertEqual(first["body"], {**TEMPLATE, "idempotencyKey": key})
        self.assertEqual(second["body"], first["body"])

    def test_send_template_uses_the_callers_key_verbatim(self):
        t = FakeTransport((202, SENT))
        client(t).whatsapp.send_template(TEMPLATE, idempotency_key="order-1234")
        self.assertEqual(t.calls[0]["body"]["idempotencyKey"], "order-1234")

    def test_whatsapp_keys_are_8_to_128_characters(self):
        t = FakeTransport()
        for bad in ("short", "x" * 129):
            with self.assertRaises(OutboxError):
                client(t).whatsapp.send_template(TEMPLATE, idempotency_key=bad)
        self.assertEqual(t.calls, [])

    def test_send_reply_with_buttons(self):
        t = FakeTransport((202, SENT))
        reply = {"to": "2348012345678", "text": "Pick one", "replyTo": "wamid.in", "buttons": [{"id": "a", "title": "Yes"}, {"id": "b", "title": "No"}]}
        client(t).whatsapp.send_reply(reply, idempotency_key="reply-0001")
        call = t.calls[0]
        self.assertEqual((call["method"], call["url"]), ("POST", "https://outboxstack.app/v1/whatsapp/replies"))
        self.assertEqual(call["body"], {**reply, "idempotencyKey": "reply-0001"})

    def test_opted_out_error_carries_the_code_and_the_key(self):
        t = FakeTransport((403, {"error": "recipient opted out", "code": "recipient_opted_out"}))
        with self.assertRaises(OutboxApiError) as caught:
            client(t).whatsapp.send_template(TEMPLATE, idempotency_key="order-1234")
        e = caught.exception
        self.assertEqual((e.status, e.code, e.idempotency_key), (403, "recipient_opted_out", "order-1234"))
        self.assertEqual(len(t.calls), 1)

    def test_list_templates_page_normalises_the_cursor_and_null_templates(self):
        t = FakeTransport((200, {"templates": None, "nextCursor": ""}), (200, {"templates": [{"id": "1"}], "nextCursor": "c1"}))
        wa = client(t).whatsapp
        self.assertEqual(wa.list_templates_page(), {"templates": [], "next": None})
        self.assertEqual(wa.list_templates_page(phone_number_id="123456", after="c0"), {"templates": [{"id": "1"}], "next": "c1"})
        self.assertEqual(t.calls[0]["url"], "https://outboxstack.app/v1/whatsapp/templates")
        self.assertEqual(t.calls[1]["url"], "https://outboxstack.app/v1/whatsapp/templates?phoneNumberId=123456&after=c0")

    def test_iter_templates_walks_pages_passing_after(self):
        t = FakeTransport((200, {"templates": [{"id": "1"}, {"id": "2"}], "nextCursor": "c1"}), (200, {"templates": [{"id": "3"}], "nextCursor": ""}))
        ids = [x["id"] for x in client(t).whatsapp.iter_templates(phone_number_id="123456")]
        self.assertEqual(ids, ["1", "2", "3"])
        self.assertEqual(t.calls[0]["url"], "https://outboxstack.app/v1/whatsapp/templates?phoneNumberId=123456")
        self.assertEqual(t.calls[1]["url"], "https://outboxstack.app/v1/whatsapp/templates?phoneNumberId=123456&after=c1")

    def test_list_templates_returns_the_first_page(self):
        t = FakeTransport((200, {"templates": [{"id": "1"}], "nextCursor": "c1"}))
        self.assertEqual(client(t).whatsapp.list_templates(), [{"id": "1"}])
        self.assertEqual(len(t.calls), 1)

    def test_disconnect_rejects_a_non_numeric_id_without_a_request(self):
        t = FakeTransport()
        for bad in ("../x", "12ab45", "123", ""):
            with self.assertRaises(OutboxError):
                client(t).whatsapp.disconnect(bad)
        self.assertEqual(t.calls, [])

    def test_disconnect_is_not_retried(self):
        t = FakeTransport((503, {"error": "busy"}), (200, {"ok": True}))
        with self.assertRaises(OutboxApiError):
            client(t).whatsapp.disconnect("109876543210")
        self.assertEqual(len(t.calls), 1)
        self.assertEqual((t.calls[0]["method"], t.calls[0]["url"]), ("DELETE", "https://outboxstack.app/v1/whatsapp/connections/109876543210"))

    def test_disconnect_returns_the_result(self):
        result = {"ok": True, "disconnected": True, "phoneNumberId": "109876543210"}
        self.assertEqual(client(FakeTransport((200, result))).whatsapp.disconnect("109876543210"), result)

    def test_create_template_is_not_retried(self):
        t = FakeTransport((503, {"error": "busy"}), (200, {"id": "1"}))
        template = {"name": "order_update", "language": "en_US", "category": "UTILITY", "body": "Hi {{1}}"}
        with self.assertRaises(OutboxApiError):
            client(t).whatsapp.create_template(template, phone_number_id="123456")
        self.assertEqual(len(t.calls), 1)
        self.assertEqual((t.calls[0]["method"], t.calls[0]["url"]), ("POST", "https://outboxstack.app/v1/whatsapp/templates?phoneNumberId=123456"))
        self.assertEqual(t.calls[0]["body"], template)

    def test_get_connection_passes_the_number_in_the_query_and_unwraps(self):
        connection = {"wabaId": "w1", "phoneNumberId": "123456", "displayPhoneNumber": "+234 801 234 5678"}
        t = FakeTransport((200, {"connection": connection}), (200, {"connection": None}))
        wa = client(t).whatsapp
        self.assertEqual(wa.get_connection(phone_number_id="123456"), connection)
        self.assertIsNone(wa.get_connection())
        self.assertEqual(t.calls[0]["url"], "https://outboxstack.app/v1/whatsapp/connection?phoneNumberId=123456")
        self.assertEqual(t.calls[1]["url"], "https://outboxstack.app/v1/whatsapp/connection")

    def test_list_messages_and_connections_unwrap_their_arrays(self):
        t = FakeTransport((200, {"messages": [{"id": "m1"}]}), (200, {"connections": [{"phoneNumberId": "123456"}]}))
        wa = client(t).whatsapp
        self.assertEqual(wa.list_messages(phone_number_id="123456"), [{"id": "m1"}])
        self.assertEqual(wa.list_connections(), [{"phoneNumberId": "123456"}])
        self.assertEqual(t.calls[0]["url"], "https://outboxstack.app/v1/whatsapp/messages?phoneNumberId=123456")
        self.assertEqual(t.calls[1]["url"], "https://outboxstack.app/v1/whatsapp/connections")

    def test_connect_puts_the_input_and_retries(self):
        t = FakeTransport((503, {"error": "busy"}), (200, {"ok": True}))
        body = {"wabaId": "w1", "phoneNumberId": "123456", "accessToken": "tok", "externalRef": "cust_1"}
        self.assertEqual(client(t).whatsapp.connect(body), {"ok": True})
        self.assertEqual(len(t.calls), 2)
        self.assertEqual((t.calls[1]["method"], t.calls[1]["url"], t.calls[1]["body"]), ("PUT", "https://outboxstack.app/v1/whatsapp/connection", body))

    def test_create_onboarding_link_posts_the_options(self):
        link = {"token": "t", "url": "https://outboxstack.app/connect/t", "expiresAt": "2026-12-19T10:00:00Z"}
        t = FakeTransport((200, link), (200, link))
        wa = client(t).whatsapp
        self.assertEqual(wa.create_onboarding_link({"externalRef": "cust_1", "expiresInMinutes": 30}), link)
        wa.create_onboarding_link()
        self.assertEqual((t.calls[0]["method"], t.calls[0]["url"]), ("POST", "https://outboxstack.app/v1/whatsapp/onboarding-links"))
        self.assertEqual(t.calls[0]["body"], {"externalRef": "cust_1", "expiresInMinutes": 30})
        self.assertEqual(t.calls[1]["body"], {})

    def test_verify_webhook_returns_a_whatsapp_message_received_event(self):
        body = b'{"type":"whatsapp.message.received","created_at":"2026-12-19T10:00:00Z","data":{"message_id":"wamid.in","from":"2348012345678","profile_name":"Ada","type":"text","text":"Hello","reply_id":"","timestamp":"1700000000","phone_number_id":"123456","waba_id":"w1"}}'
        event = verify_webhook(body, WebhookTests().signed(body), WebhookTests.secret, now=1700000100)
        self.assertEqual(event["type"], "whatsapp.message.received")
        self.assertEqual((event["data"]["from"], event["data"]["text"], event["data"]["phone_number_id"]), ("2348012345678", "Hello", "123456"))


if __name__ == "__main__":
    unittest.main()
