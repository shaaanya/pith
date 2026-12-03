# Save from an iPhone with an iOS Shortcut

The Shortcut adds **Save to Pith** to the share sheet. It sends the link to Pith's HTTP endpoint.

The request below was run with `curl`. The Shortcut itself has not been built or run on a real device:
treat the steps in the Shortcuts app as UNVERIFIED.

## 1. Let the phone reach Pith

By default Pith listens only on the computer it runs on. To reach it from a phone:

- the phone and the computer must be on the same network, one you trust;
- Pith must listen on a non-loopback address, and then it **requires** a token you set yourself.

In `<home>/config.toml` (see [configuration](../configuration.md#http)):

```toml
[http]
bind = "0.0.0.0"
port = 8787
token = "replace-with-a-long-random-string"
```

`python3 -c "import secrets; print(secrets.token_urlsafe(32))"` prints a suitable token. The dashboard
uses the same token, so after changing it restart `pith` and open the new address it prints.

Then start the endpoint, next to `pith` (which reads what arrives; bare `pith` does not start the
endpoint):

```sh
pith serve-http
```

There is no TLS: anyone who can watch that network can read the token and what you send. Do not forward
the port to the internet. To use it away from home, put your own private tunnel or VPN in front
(UNVERIFIED).

## 2. Check the request from a computer

Replace the address with your computer's local IP and the token with yours:

```sh
curl -X POST http://192.168.1.20:8787/v1/inbox \
  -H "Authorization: Bearer replace-with-a-long-random-string" \
  -H "Content-Type: application/json" \
  -d '{"url": "https://example.com/article", "context": "read before Friday"}'
```

The answer looks like `{"id": "...", "status": "...", "duplicate": false}`, and `pith inbox` lists
the item.

## 3. Build the Shortcut

1. In **Shortcuts**, make a new shortcut named **Save to Pith**.
2. In its details, turn on **Show in Share Sheet** and accept **URLs** and **Text**.
3. Add **Get Contents of URL** with:
   - URL: `http://192.168.1.20:8787/v1/inbox` (your computer's address)
   - Method: **POST**
   - Headers: `Authorization` = `Bearer ` followed by your token
   - Request Body: **JSON**, with one text field `text` set to **Shortcut Input**
4. Optional: before it, add **Ask for Input** ("Why save it?") and send the answer as a second text
   field, `context`.
5. Add **Show Notification** so you see that it ran.

`text` takes a link or any other text. Send exactly one of `url` or `text`; `url` must start with
`http://` or `https://`. Every request field is listed in the
[inbox contract](../inbox-contract.md#http-ingest).

## When it fails

- `401 unauthorized`: the header does not match the token in `config.toml`.
- No connection: `pith serve-http` is not running, the address changed, or a firewall blocks the port.
- `non-loopback bind requires an explicit [http] token in config`: set `token` as above.
