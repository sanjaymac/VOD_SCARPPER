# Multi-Platform Video Search (VOD) — Streamlit Cloud upload

One keyword -> Dailymotion, Bilibili, Bilibili TV, Odysee, VK Video, OK.ru,
Rumble, Febspot, PeerTube, Internet Archive, Vimeo, Lykstage, TikTok.
Covers, hover previews, per-platform filters, CSV/JSON export.

## Files to upload (flat, no folders)

    streamlit_app.py
    bundle.zip
    requirements.txt
    runtime.txt
    packages.txt
    README.md
    .gitignore

`bundle.zip` holds `platforms/` and `copy_ui.py`. `streamlit_app.py` unpacks it
next to itself the first time it runs, so the repository does not need any
sub-folder. If you *can* upload folders, upload the unzipped `platforms/`
folder and `copy_ui.py` instead and `bundle.zip` is simply ignored.

`packages.txt` installs Node, npm and Chromium so the TikTok signer can run on
the server. TikTok is optional: without those packages the other twelve
platforms still work and TikTok shows a one-line notice.

## Deploy on Streamlit Community Cloud

1. Create a GitHub repository and upload the files above (root level).
2. <https://share.streamlit.io> -> *New app* -> pick the repo and branch,
   **Main file path** = `streamlit_app.py`.
3. Advanced settings -> Python **3.13** (matches `runtime.txt`) -> *Deploy*.
4. After pushing changes: ⋮ -> *Reboot app*.

No secrets are required. A public Vimeo token is bundled; paste your own in the
sidebar for a private 50-requests/hour quota.

## Rumble on Cloud (optional secret)

Rumble's search sits behind Cloudflare, which refuses datacenter IPs whatever
TLS fingerprint is used, so on Community Cloud Rumble usually reports
`blocked by Cloudflare`. The other platforms are unaffected. To bring it back,
add a secret with a proxy Cloudflare accepts (residential/mobile proxies work,
most datacenter ones do not):

```toml
# .streamlit/secrets.toml  (or the app's Secrets box in the dashboard)
RUMBLE_PROXY = "http://user:pass@host:port"
```

Only Rumble uses `RUMBLE_PROXY`. Setting `HTTPS_PROXY` instead routes *every*
platform through it. A failed attempt is remembered for five minutes, so the
sidebar does not stall on every search while the host stays blocked.

## Hover previews

| Platform | Preview |
| --- | --- |
| Febspot | direct CDN MP4, played in the page |
| Rumble | HLS master inlined as a blob, segments come from the CORS-open CDN |
| Odysee | its own `/embed/` player, autoplay + muted |
| TikTok | its official `player/v1` embed, autoplay + muted |
| Bilibili, Bilibili TV, VK, OK.ru, PeerTube, Internet Archive, Vimeo | their embed player, autoplay + muted |
| Dailymotion | **cover only on Cloud** — its CDN sends no CORS headers, so its HLS only plays through the local media proxy that exists when the app runs on your own machine |

## TikTok (opt-in)

TikTok is not in the default selection. Its search API refuses plain HTTP
calls that are not tied to a browsing session (`status_code 2483: Please login
your account first`), signed or not, so the adapter does what a person does:
it opens `tiktok.com/search` in headless Chromium and reads the JSON the page
itself receives. **No account and no manual cookies.**

* `packages.txt` installs `nodejs`, `npm` and `chromium`.
* On the first TikTok search the adapter runs `npm install puppeteer-core`
  (~2 MB, no browser download) and then drives the system Chromium. That takes
  a few seconds and repeats after each reboot.
* The browser keeps a guest profile in `tiktok_tools/profile-vod`, so TikTok
  sees a normal visitor rather than a bare HTTP client.
* `tiktok.com` is geo-blocked in India, so a local run needs a VPN or an
  `HTTPS_PROXY` exit. Streamlit Cloud sits outside India and needs neither.
* If the Cloud IP is refused (login wall or captcha), add a proxy secret —
  the browser and the page both use it:

  ```toml
  TIKTOK_PROXY = "http://user:pass@host:port"
  ```

* If Chromium cannot be installed, set `TIKTOK_SIGNER_URL` to a
  `tiktok-signature` server instead; that falls back to signed HTTPS, which
  TikTok now gates more aggressively.

## Notes

- Platforms are searched concurrently with a 240 s cap; the sidebar shows each
  platform's status while results stream in.
- Covers are fetched server-side (some CDNs reject foreign `Referer`s) and
  cached for an hour.
- Febspot and Rumble need one HTML/JSON lookup per video; the visible batch is
  warmed in parallel before the cards render.
