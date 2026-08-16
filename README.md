# TikTok Profile Downloader SaaS

A Streamlit SaaS app to bulk-download TikTok profile videos using [yt-dlp](https://github.com/yt-dlp/yt-dlp), with a free trial and license key system.

## Features

- **Profile downloads** — paste a TikTok profile URL and download all public videos as a ZIP
- **Free trial** — 1 profile test run, limited to 3 videos
- **Pro license** — enter a license key for unlimited profiles and videos
- **Admin panel** — generate, revoke, and reactivate license keys

## Setup

```bash
pip install -r requirements.txt
```

Optional: set an admin password (default is `admin123`):

```bash
# Windows PowerShell
$env:ADMIN_PASSWORD = "your-secure-password"

# macOS / Linux
export ADMIN_PASSWORD="your-secure-password"
```

## Run

```bash
streamlit run app.py
```

## Usage

### End users

1. Open the app in your browser.
2. Paste a profile URL like `https://www.tiktok.com/@username`.
3. Click **Fetch Profile Videos**, then **Download Videos**.
4. Save the ZIP archive to your device.
5. To unlock unlimited downloads, enter a license key in the sidebar and click **Activate License**.

### Admin

1. Open the **Admin** section in the sidebar.
2. Enter the admin password.
3. Click **Generate License Key** and copy the key for your customer.
4. Use **Revoke** / **Reactivate** to manage existing keys.

## Project structure

```
app.py              # Streamlit SaaS UI
license_manager.py  # Trial tracking and license key logic
data/               # Auto-created: licenses.json, trial_usage.json
```

## License keys

Keys use the format `TTDL-XXXX-XXXX-XXXX-XXXX`. Only a hash is stored after generation; copy the key immediately when creating it in the admin panel.

## Requirements

- Python 3.10+
- Internet connection
