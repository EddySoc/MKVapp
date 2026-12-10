#-------------------------------------------------------------------------------
# Name:        actions_download.py
# Purpose:
#
# Author:      EddyS
#
# Created:     28/06/2025
# Copyright:   (c) EddyS 2025
# Licence:     <your licence>
#-------------------------------------------------------------------------------

# popup_actions/actions_download.py

import os
import requests
import subprocess
from decorators.decorators import menu_tag


def _no_console_subprocess_kwargs():
    """Hide console windows for CLI tools when the app runs without a console."""
    if os.name != 'nt':
        return {}

    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    return {
        'startupinfo': startupinfo,
        'creationflags': getattr(subprocess, 'CREATE_NO_WINDOW', 0),
    }

def get_opensub_api_key():
    from config.smart_config_manager import get_config_manager

    api_config = get_config_manager().get("API_cfg", "opensubtitles", {})
    return api_config.get("api_key") if isinstance(api_config, dict) else None

@menu_tag(label="Download Sub", icon="🔽", group="videos")
def download_subtitles_for_selected(app=None):
    from shared_data import get_shared
    from utils.text_helpers import tb_update
    s = get_shared()
    app = app or s.app
    
    # Close any open menus immediately
    app.update_idletasks()
    app.update()
    
    # Get selected files first to count them
    selection = app.lb_files.listbox.curselection()
    if not selection:
        from utils import update_tbinfo
        update_tbinfo("⚠️ No files selected.", "geel")
        return
    
    tb_update('tb_info', f"🔽 Download Sub - {len(selection)} file(s)", "normal")
    
    process_selected_files(app, _download_subtitle_logic)
    
    # Refresh the listbox to show downloaded subtitles
    from utils.scan_helpers import reload
    reload(app)

def _download_subtitle_logic(app, video_path, file_name):
    from config.smart_config_manager import get_config_manager
    from utils.text_helpers import tb_update
    config_mgr = get_config_manager()
    lang_code3 = config_mgr.get("persistent_cfg", "Language", "eng")
    lang_dict = config_mgr.data.get("lang_dict", {})
    lang_code2 = lang_dict.get(lang_code3, ["en"])[0]
    method = config_mgr.get("persistent_cfg", "SubtitleMethod", "api")

    tb_update('tb_info', f"🔽 Downloading: {file_name}", "normal")
    
    try:
        if method == "filebot":
            subtitle_path = _download_with_filebot(video_path, lang_code2)
        else:
            subtitle_path = _download_with_opensubtitles(video_path, lang_code2, lang_code3)
    except Exception as e:
        from utils import log_error

        if method != "filebot" and isinstance(e, requests.Timeout):
            reason = "The subtitle service did not respond in time. Check your connection and try again."
        elif method != "filebot" and isinstance(e, requests.ConnectionError):
            reason = "Could not connect to the subtitle service. Check your internet connection and try again."
        else:
            reason = str(e)
        message = f"❌ Subtitle download failed for {file_name}: {reason}"
        log_error(message)
        return False

    tb_update('tb_info', f"✅ Subtitle saved: {subtitle_path}", "groen")
    return True

def _download_with_opensubtitles(video_path, lang_code2, lang_code3):
    video_path = os.path.abspath(video_path)
    api_key = get_opensub_api_key()
    if not api_key:
        raise RuntimeError("OpenSubtitles API key is missing in Settings/API_cfg.json.")

    base = os.path.splitext(os.path.basename(video_path))[0]
    query = base.replace(".", " ")
    headers = {
        "Api-Key": api_key,
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "MkvTool v1.0"
    }

    search_url = f"https://api.opensubtitles.com/api/v1/subtitles?query={query}&languages={lang_code2}"
    response = requests.get(search_url, headers=headers, timeout=30)
    _raise_for_opensubtitles_status(response)
    results = response.json().get("data") or []
    if not results:
        raise LookupError(f"No {lang_code2} subtitles found for {os.path.basename(video_path)}.")

    files = results[0].get("attributes", {}).get("files", [])
    if not files:
        raise RuntimeError("OpenSubtitles search result did not contain a downloadable file.")

    download_response = requests.post(
        "https://api.opensubtitles.com/api/v1/download",
        headers=headers,
        json={"file_id": files[0]["file_id"]},
        timeout=30,
    )
    _raise_for_opensubtitles_status(download_response)
    link = download_response.json().get("link")
    if not link:
        raise RuntimeError("OpenSubtitles did not provide a download link.")

    subtitle_response = requests.get(link, timeout=30)
    subtitle_response.raise_for_status()
    text = subtitle_response.text
    if not text.strip():
        raise RuntimeError("OpenSubtitles returned an empty subtitle file.")

    output = os.path.join(os.path.dirname(video_path), f"{base}.{lang_code3}.srt")
    with open(output, "w", encoding="utf-8") as f:
        f.write(text)
    return output

def _raise_for_opensubtitles_status(response):
    try:
        response.raise_for_status()
    except requests.HTTPError as error:
        status = response.status_code
        explanations = {
            401: "The API key is invalid or was not accepted. Check Settings/API_cfg.json.",
            403: "OpenSubtitles denied access. Check your account permissions and API access.",
            429: "The OpenSubtitles request limit or quota was reached. Wait and try again.",
        }
        explanation = explanations.get(
            status,
            f"OpenSubtitles returned HTTP {status}. Check the service status and API response.",
        )
        try:
            payload = response.json()
        except ValueError:
            payload = None
        if isinstance(payload, dict):
            detail = payload.get("message") or payload.get("error")
            if isinstance(detail, str) and detail.strip():
                explanation = f"{explanation} Details: {detail.strip()}"
        raise RuntimeError(f"OpenSubtitles API error: {explanation}") from error

def _download_with_filebot(video_path, lang_code2):
    video_path = os.path.abspath(video_path)
    output_dir = os.path.dirname(os.path.abspath(video_path))
    before = {}
    with os.scandir(output_dir) as entries:
        for entry in entries:
            if entry.is_file() and entry.name.lower().endswith(".srt"):
                stat = entry.stat()
                before[entry.name] = (stat.st_size, stat.st_mtime_ns)

    try:
        result = subprocess.run(
            [
                "filebot", "-get-subtitles", video_path,
                "--lang", lang_code2,
                "--output", "srt", "--encoding", "UTF-8"
            ],
            capture_output=True,
            text=True,
            cwd=output_dir,
            **_no_console_subprocess_kwargs(),
        )
    except FileNotFoundError as e:
        raise RuntimeError("FileBot is not installed or is not available in PATH.") from e

    output_message = "\n".join(
        output.strip()
        for output in (result.stdout, result.stderr)
        if output and output.strip()
    )
    if result.returncode != 0:
        raise RuntimeError(
            _filebot_failure_message(
                output_message,
                f"FileBot exited with status {result.returncode}.",
            )
        )

    downloaded = []
    with os.scandir(output_dir) as entries:
        for entry in entries:
            if entry.is_file() and entry.name.lower().endswith(".srt"):
                stat = entry.stat()
                if before.get(entry.name) != (stat.st_size, stat.st_mtime_ns):
                    downloaded.append(entry.path)

    if not downloaded:
        failure = _filebot_failure_message(
            output_message,
            "FileBot finished without creating or updating an SRT beside the video.",
        )
        raise FileNotFoundError(
            failure
        )

    return max(downloaded, key=os.path.getmtime)

def _filebot_failure_message(output_message, fallback):
    if output_message:
        lowered_output = output_message.lower()
        has_license_error = (
            ("license" in lowered_output or "licence" in lowered_output)
            and any(word in lowered_output for word in ("expired", "expiry", "invalid"))
        )
        if has_license_error:
            return (
                "FileBot reports that its license may be expired or invalid. "
                "Check or renew the FileBot license. "
                f"FileBot details: {output_message}"
            )
        return f"{fallback} FileBot output: {output_message}"
    return fallback

def process_selected_files(app, processor_fn):
    from shared_data import get_shared
    from utils.text_helpers import tb_update
    s = get_shared()
    selection = app.lb_files.listbox.curselection()
    if not selection:
        from utils import log_error
        log_error("⚠️ No files selected.")
        return

    selected_paths = app.lb_files.get_selected_file_paths()
    if len(selected_paths) != len(selection):
        from utils import log_error
        log_error("⚠️ The selected files could not be resolved. Refresh the file list and try again.")
        return

    total = len(selected_paths)
    s.bottomrow_label.label.grid_remove()
    s.bottomrow_label.progress.grid()
    s.bottomrow_label.progress.configure(mode="determinate")
    s.bottomrow_label.progress.set(0)
    failed_count = 0

    for idx, (index, video_path) in enumerate(zip(selection, selected_paths)):
        # Add dotted line between files (not before first)
        if idx > 0:
            tb_update('tb_info', "· " * 25, "normal")
            
        file_name = os.path.basename(video_path)

        progress = (idx + 1) / total
        s.bottomrow_label.progress.set(progress)
        app.update_idletasks()

        if not video_path or not os.path.exists(video_path):
            tb_update('tb_info', f"❌ Missing: {file_name}", "rood")
            failed_count += 1
        else:
            if processor_fn(app, video_path, file_name) is False:
                failed_count += 1

        app.lb_files.deselect_item_by_index(index)

    s.bottomrow_label.progress.set(1.0)
    
    # Rescan directory to show new subtitle files
    try:
        if selected_paths:
            scan_path = os.path.dirname(selected_paths[0])
            from utils.scan_helpers import fast_scandir, update_lb
            fast_scandir(app, scan_path)
            update_lb(app)
            tb_update('tb_info', "🔄 File list refreshed", "groen")
    except Exception as e:
        tb_update('tb_info', f"⚠️ Refresh failed: {e}", "geel")

    succeeded_count = total - failed_count
    if failed_count:
        tb_update(
            'tb_info',
            f"❌ Subtitle downloads: {succeeded_count} succeeded, {failed_count} failed. See error details above.",
            "rood",
        )
    else:
        tb_update(
            'tb_info',
            f"✅ Subtitle downloads completed successfully: {succeeded_count} file(s).",
            "groen",
        )
