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
from pathlib import Path

# Auto update yt-dlp on launch
try:
    subprocess.run([sys.executable, "-m", "pip", "install", "--upgrade", "yt-dlp", "--quiet"], check=False)
except Exception:
    pass

import streamlit as st
import yt_dlp
import license_manager as lm

TIKTOK_PROFILE_PATTERN = re.compile(
    r"^https?://(?:www\.)?tiktok\.com/@([A-Za-z0-9._]+)/?(?:\?.*)?$",
    re.IGNORECASE,
)

# License Helper Functions
def custom_get_license(client_id):
    # Check active sessions in JSON first
    try:
        if os.path.exists("data/active_sessions.json"):
            with open("data/active_sessions.json", "r") as f:
                sessions = json.load(f)
            if client_id in sessions:
                return sessions[client_id]
    except Exception:
        pass
    
    # Check original license manager as fallback
    try:
        for method_name in ['get_user_license', 'get_license', 'check_license']:
            if hasattr(lm, method_name):
                res = getattr(lm, method_name)(client_id)
                if res:
                    return res
    except Exception:
        pass
    return None

def custom_activate_license(client_id, key):
    key = key.strip()
    
    # Check local generated keys first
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

    # Fallback to lm module
    try:
        for method_name in ['activate_license', 'activate_key', 'verify_license']:
            if hasattr(lm, method_name):
                func = getattr(lm, method_name)
                try:
                    res = func(client_id, key)
                except TypeError:
                    res = func(key)

                if isinstance(res, tuple):
                    return res
                elif isinstance(res, bool) and res:
                    return True, "License active!"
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

def download_single_video(args):
    url, output_folder, quality_choice = args

    if quality_choice == "High Quality (Best)":
        fmt = "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best"
    elif quality_choice == "Medium Quality (720p / Compressed)":
        fmt = "worstvideo[ext=mp4]+worstaudio[ext=m4a]/worst[ext=mp4]/worst"
    elif quality_choice == "Audio Only (MP3)":
        fmt = "bestaudio/best"
    else:
        fmt = "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best"

    ydl_opts = {
        'outtmpl': os.path.join(output_folder, '%(id)s.%(ext)s'),
        'format': fmt,
        'quiet': True,
        'no_warnings': True,
        'ignoreerrors': True,
        'nocheckcertificate': True,
        'concurrent_fragment_downloads': 5,
    }

    if quality_choice == "Audio Only (MP3)":
        ydl_opts['postprocessors'] = [{
            'key': 'FFmpegExtractAudio',
            'preferredcodec': 'mp3',
            'preferredquality': '192',
        }]

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl.download([url])
    except Exception:
        pass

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
    ydl_opts = {
        "extract_flat": True,
        "quiet": True,
        "no_warnings": True,
        "ignoreerrors": True,
    }
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(profile_url, download=False)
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
        page_title="H.M.ALI TIK TOK VD BULK DOWNLOADER",
        page_icon="🎬",
        layout="wide",
    )

    apply_custom_styles()
    init_session_state()

    st.markdown(
        """
        <div class="main-header">
            <h1>🎬 H.M.ALI TIK TOK VD BULK DOWNLOADER</h1>
            <p>Download public TikTok profile videos into a single ZIP file</p>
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
            st.info("Trial Mode Active (Limit: 5 Videos)")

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

    # Main Input Section
    profile_url = st.text_input("TikTok Profile URL", placeholder="https://www.tiktok.com/@username")

    col1, col2 = st.columns([1, 1])
    with col1:
        if st.button("Fetch Profile Videos", type="primary"):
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
        if st.button("Clear Results"):
            st.session_state.videos = []
            st.session_state.zip_bytes = None
            st.session_state.zip_filename = ""
            st.rerun()

    # Video Quality Dropdown & Download Action
    if st.session_state.videos:
        st.write(f"### Ready to Process: {len(st.session_state.videos)} videos")

        quality_choice = st.selectbox(
            "Select Video Quality / Download Option:",
            ["High Quality (Best)", "Medium Quality (720p / Compressed)", "Audio Only (MP3)"],
            index=0
        )

        if st.button("Download Videos (Fast)", type="primary"):
            progress_bar = st.progress(0)
            status_text = st.empty()
            
            # TRIAL MODE RESTRICTION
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
        )

if __name__ == "__main__":
    main()