import io
import os
import re
import tempfile
import uuid
import zipfile
import subprocess
import sys
import json
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse, urlunparse

# Auto update yt-dlp on launch.
# We install from the NIGHTLY build repo instead of plain PyPI: TikTok-related
# extractor fixes usually land in nightly first, often days before the stable
# PyPI release. Falls back to normal PyPI stable if the nightly install fails
# (e.g. no internet to GitHub).
try:
    result = subprocess.run(
        [sys.executable, "-m", "pip", "install", "--upgrade", "--quiet",
         "https://github.com/yt-dlp/yt-dlp-nightly-builds/archive/refs/heads/master.tar.gz"],
        check=False, capture_output=True, timeout=60,
    )
    if result.returncode != 0:
        raise RuntimeError("nightly install failed")
except Exception:
    try:
        subprocess.run([sys.executable, "-m", "pip", "install", "--upgrade", "yt-dlp", "--quiet"],
                        check=False, timeout=60)
    except Exception:
        pass

import time
import streamlit as st
import yt_dlp

TIKTOK_PROFILE_PATTERN = re.compile(
    r"^https?://(?:www\.)?tiktok\.com/@([A-Za-z0-9._]+)/?(?:\?.*)?$",
    re.IGNORECASE,
)

def clean_tiktok_url(raw_url: str) -> str:
    """Removes tracking query parameters like ?is_from_webapp=1&sender_device=pc"""
    try:
        parsed = urlparse(raw_url.strip())
        cleaned = urlunparse((parsed.scheme, parsed.netloc, parsed.path, '', '', ''))
        return cleaned.rstrip('/')
    except Exception:
        return raw_url.strip()

# Built-in License Helper Functions
def custom_get_license(client_id):
    try:
        if os.path.exists("data/active_sessions.json"):
            with open("data/active_sessions.json", "r") as f:
                sessions = json.load(f)
            if client_id in sessions:
                return sessions[client_id]
    except Exception:
        pass
    return None

def custom_activate_license(client_id, key):
    key = key.strip()
    try:
        if os.path.exists("data/licenses.json"):
            with open("data/licenses.json", "r") as f:
                keys_data = json.load(f)
            if key in keys_data and keys_data[key].get("status") == "active":
                os.makedirs("data", exist_ok=True)
                session_file = "data/active_sessions.json"
                try:
                    with open(session_file, "r") as f:
                        sessions = json.load(f)
                except (FileNotFoundError, json.JSONDecodeError):
                    sessions = {}

                sessions[client_id] = keys_data[key]
                with open(session_file, "w") as f:
                    json.dump(sessions, f, indent=4)
                return True, "License Activated Successfully!"
    except Exception:
        pass

    return False, "Invalid License Key!"

def custom_revoke_license(client_id):
    try:
        if os.path.exists("data/active_sessions.json"):
            with open("data/active_sessions.json", "r") as f:
                sessions = json.load(f)
            if client_id in sessions:
                del sessions[client_id]
                with open("data/active_sessions.json", "w") as f:
                    json.dump(sessions, f, indent=4)
    except Exception:
        pass
    return True

def apply_custom_styles() -> None:
    st.markdown(
        """
        <style>
        .main-header {
            text-align: center;
            padding: 1rem 0 0.5rem 0;
        }
        .main-header h1 {
            font-size: 2.3rem;
            margin-bottom: 0.25rem;
        }
        .main-header p {
            color: #555555;
            font-size: 1rem;
        }
        .stButton > button {
            border-radius: 8px;
            font-weight: 600;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )

def _base_ydl_opts(output_folder: str, fmt: str) -> dict:
    """Common yt-dlp options WITHOUT any cookie dependency."""
    return {
        'outtmpl': os.path.join(output_folder, '%(id)s.%(ext)s'),
        'format': fmt,
        'quiet': True,
        'no_warnings': True,
        'ignoreerrors': False,
        'nocheckcertificate': True,
        'concurrent_fragment_downloads': 5,
        'http_headers': {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            'Accept-Language': 'en-US,en;q=0.9',
        }
    }

def _cookie_file_path() -> str | None:
    """
    Looks for a cookies.txt file next to app.py (Netscape format, exported via
    a browser extension like 'Get cookies.txt LOCALLY'). This is far more
    reliable than --cookies-from-browser because it doesn't need to read a
    live, possibly-locked browser cookie database, and it also works when the
    browser is closed or on machines without Chrome/Edge installed.
    """
    candidate = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cookies.txt")
    if os.path.exists(candidate) and os.path.getsize(candidate) > 0:
        return candidate
    return None

def _get_format_string(quality_choice: str) -> str:
    if quality_choice == "High Quality (Best)":
        return "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best"
    elif quality_choice == "Medium Quality (720p / Compressed)":
        return "worstvideo[ext=mp4]+worstaudio[ext=m4a]/worst[ext=mp4]/worst"
    elif quality_choice == "Audio Only (MP3)":
        return "bestaudio/best"
    return "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best"

def download_single_video(args):
    """
    Downloads a TikTok video with a 3-step fallback strategy so a single
    method failing never breaks the whole download:
      1) Try WITHOUT any cookies (works for almost all public TikTok videos)
      2) If that fails, try WITH Chrome cookies (helps with restricted/private content)
      3) If Chrome cookies fail (e.g. Chrome is open & DB is locked), try Edge cookies
    """
    url, output_folder, quality_choice = args
    clean_url = clean_tiktok_url(url)
    fmt = _get_format_string(quality_choice)

    postprocessors = None
    if quality_choice == "Audio Only (MP3)":
        postprocessors = [{
            'key': 'FFmpegExtractAudio',
            'preferredcodec': 'mp3',
            'preferredquality': '192',
        }]

    attempts = []
    cookie_file = _cookie_file_path()
    if cookie_file:
        # Highest priority: a manually-exported cookies.txt works even if the
        # browser is closed and even for age-restricted / login-required posts.
        attempts.append({'cookiefile': cookie_file})
    attempts.append({})  # no cookies at all (fine for most public videos)
    attempts.append({'cookiesfrombrowser': ('chrome',)})  # chrome cookies
    attempts.append({'cookiesfrombrowser': ('edge',)})    # edge cookies fallback

    last_error = None
    for extra_opts in attempts:
        ydl_opts = _base_ydl_opts(output_folder, fmt)
        ydl_opts.update(extra_opts)
        if postprocessors:
            ydl_opts['postprocessors'] = postprocessors

        # TikTok currently runs an anti-bot "challenge" that yt-dlp sometimes
        # fails to solve on the first try (this is an upstream, TikTok-side
        # issue as of Aug 2026 — see yt-dlp issue #17403/#17414). Retrying a
        # couple of times with a short delay noticeably improves success rate.
        for retry in range(3):
            try:
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    ydl.download([clean_url])
                return True, None
            except Exception as e:
                last_error = str(e)
                lowered = last_error.lower()
                if 'cookie' in lowered:
                    # cookie-db access problem -> move to next cookie strategy, no point retrying this one
                    break
                if 'rehydration' in lowered or 'unexpected response' in lowered or 'challenge' in lowered:
                    # likely TikTok's anti-bot challenge -> worth a short retry
                    time.sleep(2 + retry * 2)
                    continue
                # any other error (deleted video, bad url, etc) -> no point retrying at all
                return False, last_error

    return False, last_error

def download_all_videos_fast(video_urls, output_folder, quality_choice, progress_bar):
    tasks = [(url, output_folder, quality_choice) for url in video_urls]
    total = len(video_urls)
    completed = 0

    with ThreadPoolExecutor(max_workers=6) as executor:
        futures = [executor.submit(download_single_video, task) for task in tasks]
        for future in futures:
            future.result()
            completed += 1
            if progress_bar and total > 0:
                progress_bar.progress(completed / total)

def fetch_profile_video_urls(profile_url: str) -> list[str]:
    clean_url = clean_tiktok_url(profile_url)
    base_opts = {
        "extract_flat": True,
        "quiet": True,
        "no_warnings": True,
        "ignoreerrors": True,
        "http_headers": {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
        }
    }

    attempts = []
    cookie_file = _cookie_file_path()
    if cookie_file:
        attempts.append({'cookiefile': cookie_file})
    attempts.append({})
    attempts.append({'cookiesfrombrowser': ('chrome',)})
    attempts.append({'cookiesfrombrowser': ('edge',)})

    info = None
    for extra_opts in attempts:
        ydl_opts = dict(base_opts)
        ydl_opts.update(extra_opts)
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(clean_url, download=False)
            if info:
                break
        except Exception as e:
            if 'cookie' not in str(e).lower():
                break
            continue

    if not info:
        return []

    entries = info.get("entries", [])
    urls = []
    for entry in entries:
        if not entry:
            continue
        url = entry.get("url") or entry.get("webpage_url")
        if url:
            urls.append(url)
    return list(dict.fromkeys(urls))

def create_zip_archive(folder_path: str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for root, _, files in os.walk(folder_path):
            for file in files:
                file_path = os.path.join(root, file)
                arcname = os.path.relpath(file_path, folder_path)
                zf.write(file_path, arcname)
    return buffer.getvalue()

def init_session_state() -> None:
    if "client_id" not in st.session_state:
        st.session_state.client_id = str(uuid.uuid4())
    if "videos" not in st.session_state:
        st.session_state.videos = []
    if "zip_bytes" not in st.session_state:
        st.session_state.zip_bytes = None
    if "zip_filename" not in st.session_state:
        st.session_state.zip_filename = ""

def main() -> None:
    st.set_page_config(
        page_title="H.M.ALI TIK TOK VD DOWNLOADER",
        page_icon="🎬",
        layout="wide",
    )

    apply_custom_styles()
    init_session_state()

    st.markdown(
        """
        <div class="main-header">
            <h1>🎬 H.M.ALI TIK TOK VD DOWNLOADER</h1>
            <p>Download Single Videos or Bulk Profile Videos Easily</p>
        </div>
        """,
        unsafe_allow_html=True,
    )

    # Sidebar: Account & License System
    with st.sidebar:
        st.header("Account Settings")
        client_id = st.session_state.client_id

        user_license = custom_get_license(client_id)
        license_input = st.text_input("Enter license key", type="password")

        if st.button("Activate License"):
            if license_input:
                ok, msg = custom_activate_license(client_id, license_input)
                if ok:
                    st.success(msg)
                    st.rerun()
                else:
                    st.error(msg)

        if user_license:
            plan_name = user_license.get('plan', 'Pro Ultra') if isinstance(user_license, dict) else "Pro Ultra"
            st.success(f"License Active: {plan_name}")
            if st.button("Sign Out"):
                custom_revoke_license(client_id)
                st.rerun()
        else:
            st.info("Trial Mode Active (Limit: 5 Videos in Bulk)")

        st.divider()

        # ADMIN PANEL
        st.header("Admin Panel")
        admin_pass = st.text_input("Admin Password", type="password")
        if admin_pass == "admin123":
            st.success("Admin Access Granted!")
            if st.button("Generate New License Key"):
                new_key = f"PRO-{uuid.uuid4().hex[:8].upper()}"

                os.makedirs("data", exist_ok=True)
                file_path = "data/licenses.json"
                try:
                    with open(file_path, "r") as f:
                        keys_data = json.load(f)
                except (FileNotFoundError, json.JSONDecodeError):
                    keys_data = {}

                keys_data[new_key] = {"plan": "Pro Ultra", "status": "active"}

                with open(file_path, "w") as f:
                    json.dump(keys_data, f, indent=4)

                st.info("New Key Generated:")
                st.code(new_key)

    # TAB SELECTION
    tab1, tab2 = st.tabs(["🎥 Single Video Downloader", "📦 Bulk Profile Downloader"])

    # TAB 1: SINGLE VIDEO DOWNLOADER
    with tab1:
        st.subheader("Download Single TikTok Video")
        single_url = st.text_input(
            "TikTok Video Link",
            placeholder="https://www.tiktok.com/@username/video/1234567890123456789",
            key="single_video_input"
        )

        single_quality = st.selectbox(
            "Select Quality / Format:",
            ["High Quality (Best)", "Medium Quality (720p / Compressed)", "Audio Only (MP3)"],
            key="single_quality_select"
        )

        if st.button("Download This Video", type="primary", key="btn_single_download"):
            if not single_url or "tiktok.com" not in single_url:
                st.error("Please enter a valid TikTok video URL.")
            else:
                with st.spinner("Downloading video... Please wait!"):
                    with tempfile.TemporaryDirectory() as temp_dir:
                        success, err = download_single_video((single_url, temp_dir, single_quality))

                        downloaded_files = os.listdir(temp_dir)
                        if success and downloaded_files:
                            file_path = os.path.join(temp_dir, downloaded_files[0])
                            file_name = downloaded_files[0]
                            with open(file_path, "rb") as f:
                                video_data = f.read()

                            mime_type = "audio/mp3" if single_quality == "Audio Only (MP3)" else "video/mp4"
                            st.success("Video downloaded successfully!")
                            st.download_button(
                                label="💾 Save File to PC",
                                data=video_data,
                                file_name=file_name,
                                mime=mime_type,
                                type="primary",
                                use_container_width=True
                            )
                        else:
                            err_text = err if err else "File not found"
                            err_lower = err_text.lower()
                            if "log in" in err_lower or "cookies-from-browser" in err_lower or "not comfortable" in err_lower:
                                st.error(
                                    "🔒 Ye video age-restricted / sensitive-content hai — TikTok isay dekhne ke liye "
                                    "logged-in account ki cookies maangta hai."
                                )
                                st.info(
                                    "Fix: 'Get cookies.txt LOCALLY' Chrome extension se tiktok.com login karke "
                                    "cookies export karein, aur us file ko 'cookies.txt' naam se app.py wale folder "
                                    "mein rakh dein, phir app dobara start karein."
                                )
                                with st.expander("Technical details"):
                                    st.code(err_text)
                            elif "rehydration" in err_lower or "unexpected response" in err_lower or "challenge" in err_lower:
                                st.error(
                                    "TikTok is currently blocking this download with an anti-bot check "
                                    "(this is a known issue on TikTok's side, affecting yt-dlp users everywhere "
                                    "right now — not specific to your app or this video). "
                                    "Please try again in a few minutes, or try a different video link."
                                )
                                with st.expander("Technical details"):
                                    st.code(err_text)
                            else:
                                st.error(f"Could not download video. Error details: {err_text}")

    # TAB 2: BULK PROFILE DOWNLOADER
    with tab2:
        st.subheader("Download Full Profile Videos in Bulk")
        profile_url = st.text_input("TikTok Profile URL", placeholder="https://www.tiktok.com/@username", key="bulk_profile_input")

        col1, col2 = st.columns([1, 1])
        with col1:
            if st.button("Fetch Profile Videos", type="primary", key="btn_fetch_bulk"):
                if not profile_url or not TIKTOK_PROFILE_PATTERN.match(profile_url):
                    st.error("Please enter a valid TikTok profile URL.")
                else:
                    with st.spinner("Fetching videos..."):
                        urls = fetch_profile_video_urls(profile_url)
                        st.session_state.videos = urls
                        st.session_state.zip_bytes = None
                        st.session_state.zip_filename = ""
                        if urls:
                            st.success(f"Found {len(urls)} videos on this profile!")
                        else:
                            st.warning("No videos found or profile is private.")

        with col2:
            if st.button("Clear Results", key="btn_clear_bulk"):
                st.session_state.videos = []
                st.session_state.zip_bytes = None
                st.session_state.zip_filename = ""
                st.rerun()

        if st.session_state.videos:
            st.write(f"### Ready to Process: {len(st.session_state.videos)} videos")

            quality_choice = st.selectbox(
                "Select Video Quality / Download Option:",
                ["High Quality (Best)", "Medium Quality (720p / Compressed)", "Audio Only (MP3)"],
                index=0,
                key="bulk_quality_select"
            )

            if st.button("Download Videos (Fast)", type="primary", key="btn_start_bulk_download"):
                progress_bar = st.progress(0)
                status_text = st.empty()

                videos_to_download = st.session_state.videos
                if not user_license:
                    max_trial_videos = 5
                    if len(videos_to_download) > max_trial_videos:
                        st.warning(f"⚠️ Trial Mode: Sirf pehli {max_trial_videos} videos download hongi. Unlimited downloads ke liye License Key activate karein.")
                        videos_to_download = videos_to_download[:max_trial_videos]

                with tempfile.TemporaryDirectory() as temp_dir:
                    status_text.info(f"Downloading {len(videos_to_download)} videos in {quality_choice} mode... Please wait!")
                    download_all_videos_fast(videos_to_download, temp_dir, quality_choice, progress_bar)

                    status_text.info("Creating ZIP file...")
                    zip_bytes = create_zip_archive(temp_dir)

                    username_match = TIKTOK_PROFILE_PATTERN.match(profile_url)
                    username = username_match.group(1) if username_match else "tiktok"
                    zip_filename = f"{username}_tiktok_videos.zip"

                    st.session_state.zip_bytes = zip_bytes
                    st.session_state.zip_filename = zip_filename
                    status_text.success("Complete!")

        if st.session_state.zip_bytes:
            size_mb = len(st.session_state.zip_bytes) / (1024 * 1024)
            st.caption(f"Archive size: {size_mb:.2f} MB")
            st.download_button(
                label="Save ZIP Archive",
                data=st.session_state.zip_bytes,
                file_name=st.session_state.zip_filename,
                mime="application/zip",
                type="primary",
                use_container_width=True,
                key="btn_save_zip"
            )

if __name__ == "__main__":
    main()
