# Multi-Platform Video Search (VOD) — Streamlit Cloud upload

One keyword -> Dailymotion, Bilibili, Bilibili TV, Odysee, VK Video, OK.ru,
Rumble, Febspot, PeerTube, Internet Archive, Vimeo, Lykstage.
Covers, hover previews, per-platform filters, CSV/JSON export.

## Files to upload (flat, no folders)

    streamlit_app.py
    bundle.zip
    requirements.txt
    runtime.txt
    README.md
    .gitignore

`bundle.zip` holds `platforms/` and `copy_ui.py`. `streamlit_app.py` unpacks it
next to itself the first time it runs, so the repository does not need any
sub-folder. If you *can* upload folders, upload the unzipped `platforms/`
folder and `copy_ui.py` instead and `bundle.zip` is simply ignored.

## Deploy on Streamlit Community Cloud

1. Create a GitHub repository and upload the files above (root level).
2. <https://share.streamlit.io> -> *New app* -> pick the repo and branch,
   **Main file path** = `streamlit_app.py`.
3. Advanced settings -> Python **3.13** (matches `runtime.txt`) -> *Deploy*.
4. After pushing changes: ⋮ -> *Reboot app*.

No secrets are required. A public Vimeo token is bundled; paste your own in the
sidebar for a private 50-requests/hour quota.

## Hover previews

| Platform | Preview |
| --- | --- |
| Febspot | direct CDN MP4, played in the page |
| Rumble | HLS master inlined as a blob, segments come from the CORS-open CDN |
| Odysee | its own `/embed/` player, autoplay + muted |
| Bilibili, Bilibili TV, VK, OK.ru, PeerTube, Internet Archive, Vimeo | their embed player, autoplay + muted |
| Dailymotion | **cover only on Cloud** — its CDN sends no CORS headers, so its HLS only plays through the local media proxy that exists when the app runs on your own machine |

## Notes

- Platforms are searched concurrently with a 240 s cap; the sidebar shows each
  platform's status while results stream in.
- Covers are fetched server-side (some CDNs reject foreign `Referer`s) and
  cached for an hour.
- Febspot and Rumble need one HTML/JSON lookup per video; the visible batch is
  warmed in parallel before the cards render.
