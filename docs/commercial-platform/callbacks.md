# Provider callbacks

An optional process that receives what message providers report after a notice
leaves the store: whether it arrived, and whether the customer replied STOP.
It serves nothing else. It has no staff, customer or video routes.

## Do you need it

| Channel | Without callbacks | With callbacks |
| --- | --- | --- |
| SMS result | Polled about every four minutes for up to three days | Immediate |
| SMS STOP | Only the provider blocks the number. The store does not learn of it until a later send is rejected | Recorded at once |
| WhatsApp result | Stays accepted. Meta offers no way to ask | Recorded, including read |
| WhatsApp STOP | Not received | Recorded at once |
| Email bounce | Only immediate rejections by the mail server | Same. There is no email route |

Without a public address, keep it off. Customers can still withdraw consent in
their portal or at the counter.

## Install

1. Choose a hostname used by nothing else and add it to the private settings
   file as `"callback_origin": "https://hooks.example.org"`. It must differ from
   the staff and portal origins.
2. Start it next to the other two processes, under the same account:
   `python -m commercial.callbacks /private/commercial.json --port 8767`.
   It listens on 127.0.0.1 only. The [installer](deployment.md) registers it as
   `commercial-callbacks.service`.
3. Point an HTTPS gateway at it and forward only `/callbacks/`.
4. Register the addresses with each provider.

| Provider | Address | Signature |
| --- | --- | --- |
| Twilio, message status | `/callbacks/sms/status`, also as `sms.status_callback_url` | `X-Twilio-Signature` |
| Twilio, incoming messages | `/callbacks/sms/messages` | `X-Twilio-Signature` |
| Own HTTPS gateway | The same two addresses | `X-Sms-Timestamp` and `X-Sms-Signature`, HMAC-SHA256 of `<timestamp>.<body>` |
| Meta WhatsApp | `/callbacks/whatsapp` | `X-Hub-Signature-256` with the app secret |

Meta asks for a verify token when you register the address. Print it with
`python -m commercial.callbacks /private/commercial.json --show-verify-token`.
It is derived from the installation secret, so it changes if that secret does.

## Behavior

- An unsigned or altered request changes nothing and gets 403.
- The signed address comes from `callback_origin`, never from the Host header.
- The answer is 204 when an event was applied, was a repetition or belongs to
  no notice, such as the result of a verification code. Storage trouble gets
  503, so the provider tries again.
- One sender can serve several organizations. A STOP applies to all of them.
- A late WhatsApp STOP still counts. A late START does not. START removes only
  the provider's block and never grants consent.
- Message text and phone numbers are neither stored nor logged.

## When another channel is used

With the preferred-with-fallback strategy, the next authorized channel is used
only when the previous one certainly delivered nothing: it rejected the message,
its retries ran out, or the owner turned it off. An uncertain result never
moves to another channel, because the customer may already have the message.

## Not tested

Signatures, repetitions and grouped events were tested with synthetic requests.
No real Twilio, Meta or carrier account has been connected.
