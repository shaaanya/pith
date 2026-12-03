# Save the current page with a bookmarklet

A bookmarklet is a bookmark that runs a line of JavaScript. This one opens your dashboard with the
**Save something** dialog already holding the address of the page you were reading. You press **Save**.

It works in a browser on the computer that runs Pith. For a phone, use the
[iOS Shortcut](ios-shortcut.md).

## Set it up

1. Start Pith with `pith`.
2. Open the `dashboard:` address it prints (it ends in `?token=...`) in the browser you want to save
   from. That signs the browser in.
3. Create a new bookmark, name it **Save to Pith**, and paste this as its address:

```text
javascript:void(window.open('http://127.0.0.1:8777/#/?save='+encodeURIComponent(location.href),'_blank','noopener'))
```

If you start Pith with `--port`, put that port in place of `8777`. Use the same host name as the
printed address: the sign-in for `127.0.0.1` does not carry over to `localhost`.

## Use it

Click the bookmark on any page. A new tab opens with the link filled in. Add why you are saving it if
you like, then press **Save**.

## When it does not save

- **"Not signed in"**: the sign-in lasts 7 days. Open the printed `?token=...` address again, then
  click the bookmarklet once more.
- **The tab cannot connect**: Pith is not running.

## Why it asks you to press Save

Any website can open that dashboard address, so Pith never saves from the link alone. The bookmarklet
also holds no token, so the page you are on never sees one. A page script cannot post to the
[HTTP endpoint](../configuration.md#http) directly: it sends no CORS headers.

Tried in Chromium. Other browsers are UNVERIFIED.
