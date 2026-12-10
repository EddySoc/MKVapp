import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from actions.lb_files.subtitles import download
from widgets.config_frame import Config_Frame


class SubtitleDownloadTests(unittest.TestCase):
    def test_api_key_is_read_from_api_config_section(self):
        with patch("config.smart_config_manager.get_config_manager") as get_config_manager:
            get_config_manager.return_value.get.return_value = {"api_key": "test-key"}

            self.assertEqual(download.get_opensub_api_key(), "test-key")

    def test_filebot_writes_and_reports_subtitle_next_to_video(self):
        with tempfile.TemporaryDirectory() as tmp:
            video_path = Path(tmp) / "Film.mkv"
            video_path.touch()

            def run_filebot(_command, cwd, **_kwargs):
                (Path(cwd) / "Film.nl.srt").write_text("subtitle", encoding="utf-8")
                return SimpleNamespace(returncode=0, stdout="Done", stderr="")

            with patch.object(download.subprocess, "run", side_effect=run_filebot) as run:
                output = download._download_with_filebot(str(video_path), "nl")

            self.assertEqual(Path(output), Path(tmp) / "Film.nl.srt")
            self.assertEqual(run.call_args.kwargs["cwd"], tmp)
            self.assertNotIn("-non-strict", run.call_args.args[0])

    def test_filebot_success_without_output_is_reported_as_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            video_path = Path(tmp) / "Film.mkv"
            video_path.touch()
            result = SimpleNamespace(returncode=0, stdout="Done", stderr="")

            with patch.object(download.subprocess, "run", return_value=result):
                with self.assertRaisesRegex(FileNotFoundError, "without creating or updating.*Done"):
                    download._download_with_filebot(str(video_path), "nl")

    def test_filebot_expired_license_is_identified_in_failure_message(self):
        with tempfile.TemporaryDirectory() as tmp:
            video_path = Path(tmp) / "Film.mkv"
            video_path.touch()
            result = SimpleNamespace(
                returncode=1,
                stdout="Your FileBot license has expired.",
                stderr="",
            )

            with patch.object(download.subprocess, "run", return_value=result):
                with self.assertRaisesRegex(
                    RuntimeError,
                    "FileBot reports that its license may be expired or invalid.*license has expired",
                ):
                    download._download_with_filebot(str(video_path), "nl")

    def test_opensubtitles_saves_the_response_and_returns_its_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            video_path = Path(tmp) / "Film.mkv"
            video_path.touch()
            search_response = SimpleNamespace(
                raise_for_status=lambda: None,
                json=lambda: {"data": [{"attributes": {"files": [{"file_id": 42}]}}]},
            )
            download_response = SimpleNamespace(
                raise_for_status=lambda: None,
                json=lambda: {"link": "https://example.test/subtitle"},
            )
            subtitle_response = SimpleNamespace(
                raise_for_status=lambda: None,
                text="1\n00:00:01,000 --> 00:00:02,000\nHello\n",
            )

            with (
                patch.object(download, "get_opensub_api_key", return_value="test-key"),
                patch.object(download.requests, "get", side_effect=[search_response, subtitle_response]),
                patch.object(download.requests, "post", return_value=download_response),
            ):
                output = download._download_with_opensubtitles(str(video_path), "en", "eng")

            self.assertEqual(Path(output), Path(tmp) / "Film.eng.srt")
            self.assertIn("Hello", Path(output).read_text(encoding="utf-8"))

    def test_opensubtitles_rejected_api_key_has_actionable_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            video_path = Path(tmp) / "Film.mkv"
            video_path.touch()
            response = SimpleNamespace(
                status_code=401,
                json=lambda: {"message": "Invalid API key"},
            )

            def reject_request():
                error = download.requests.HTTPError("401 Client Error")
                raise error

            response.raise_for_status = reject_request
            with (
                patch.object(download, "get_opensub_api_key", return_value="invalid-key"),
                patch.object(download.requests, "get", return_value=response),
            ):
                with self.assertRaisesRegex(
                    RuntimeError,
                    "API key is invalid or was not accepted.*Invalid API key",
                ):
                    download._download_with_opensubtitles(str(video_path), "en", "eng")

    def test_failed_download_does_not_report_success(self):
        config_mgr = SimpleNamespace(
            data={"lang_dict": {"dut": ["nl"]}},
            get=lambda _section, key, default: {
                "Language": "dut", "SubtitleMethod": "filebot"
            }.get(key, default),
        )
        with (
            patch("config.smart_config_manager.get_config_manager", return_value=config_mgr),
            patch("utils.text_helpers.tb_update") as tb_update,
            patch("utils.log_error") as log_error,
            patch.object(download, "_download_with_filebot", side_effect=RuntimeError("FileBot missing")),
        ):
            result = download._download_subtitle_logic(None, "C:\\Videos\\Film.mkv", "Film.mkv")

        messages = [call.args[1] for call in tb_update.call_args_list]
        self.assertFalse(result)
        self.assertEqual(log_error.call_count, 1)
        self.assertIn("Subtitle download failed", log_error.call_args.args[0])
        self.assertFalse(any("Subtitle saved" in message for message in messages))

    def test_download_uses_current_configured_method_and_language(self):
        config_mgr = SimpleNamespace(
            data={"lang_dict": {"dut": ["nl"]}},
            get=lambda _section, key, default: {
                "Language": "dut", "SubtitleMethod": "api"
            }.get(key, default),
        )
        with (
            patch("config.smart_config_manager.get_config_manager", return_value=config_mgr),
            patch("utils.text_helpers.tb_update"),
            patch.object(download, "_download_with_opensubtitles", return_value="Film.dut.srt") as opensubtitles,
            patch.object(download, "_download_with_filebot") as filebot,
        ):
            download._download_subtitle_logic(None, "Film.mkv", "Film.mkv")

        opensubtitles.assert_called_once_with("Film.mkv", "nl", "dut")
        filebot.assert_not_called()

    def test_changed_method_is_persisted_when_settings_use_copy(self):
        config_mgr = SimpleNamespace(data={"persistent_cfg": {}}, set=Mock())
        frame = SimpleNamespace(
            cfg={},
            config_mgr=config_mgr,
            method_var=SimpleNamespace(get=lambda: "api"),
        )
        with (
            patch("widgets.config_frame.ct.CTkLabel"),
            patch("widgets.config_frame.ct.CTkRadioButton") as radio,
            patch("utils.log_settings"),
        ):
            Config_Frame._build_subtitle_method_options(frame, 0)
            radio.call_args_list[1].kwargs["command"]()

        config_mgr.set.assert_called_once_with("persistent_cfg", "SubtitleMethod", "api")
        self.assertEqual(frame.cfg["SubtitleMethod"], "api")

    def test_changed_download_language_is_persisted_when_settings_use_copy(self):
        config_mgr = SimpleNamespace(data={"persistent_cfg": {}}, set=Mock())
        frame = SimpleNamespace(cfg={}, config_mgr=config_mgr)
        variable = SimpleNamespace(get=lambda: "dut", set=Mock())
        with (
            patch("widgets.config_frame.ct.CTkLabel"),
            patch("widgets.config_frame.ct.CTkOptionMenu") as option,
            patch("utils.log_settings"),
        ):
            Config_Frame._build_option(frame, "Language", ["dut"], variable, 0, "Language")
            option.call_args.kwargs["command"]("dut")

        config_mgr.set.assert_called_once_with("persistent_cfg", "Language", "dut")
        self.assertEqual(frame.cfg["Language"], "dut")

    def test_selected_file_path_is_not_replaced_by_same_named_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            selected = Path(tmp) / "series-one" / "S03E01.mkv"
            other = Path(tmp) / "series-two" / "S03E01.mkv"
            selected.parent.mkdir()
            other.parent.mkdir()
            selected.touch()
            other.touch()
            lb = SimpleNamespace(
                listbox=SimpleNamespace(curselection=lambda: (0,)),
                get_selected_file_paths=lambda: [str(selected)],
                deselect_item_by_index=Mock(),
            )
            app = SimpleNamespace(
                lb_files=lb,
                file_path_map={"S03E01.mkv": str(other)},
                update_idletasks=Mock(),
            )
            shared = SimpleNamespace(bottomrow_label=SimpleNamespace(label=Mock(), progress=Mock()))
            processor = Mock()
            with (
                patch("shared_data.get_shared", return_value=shared),
                patch("utils.text_helpers.tb_update"),
                patch("utils.scan_helpers.fast_scandir"),
                patch("utils.scan_helpers.update_lb"),
            ):
                download.process_selected_files(app, processor)

            processor.assert_called_once_with(app, str(selected), "S03E01.mkv")

    def test_batch_summary_keeps_failed_downloads_visible_after_refresh(self):
        with tempfile.TemporaryDirectory() as tmp:
            video_path = Path(tmp) / "Film.mkv"
            video_path.touch()
            lb = SimpleNamespace(
                listbox=SimpleNamespace(curselection=lambda: (0,)),
                get_selected_file_paths=lambda: [str(video_path)],
                deselect_item_by_index=Mock(),
            )
            app = SimpleNamespace(
                lb_files=lb,
                update_idletasks=Mock(),
            )
            shared = SimpleNamespace(
                bottomrow_label=SimpleNamespace(label=Mock(), progress=Mock())
            )
            tb_update = Mock()

            with (
                patch("shared_data.get_shared", return_value=shared),
                patch("utils.text_helpers.tb_update", tb_update),
                patch("utils.scan_helpers.fast_scandir"),
                patch("utils.scan_helpers.update_lb"),
            ):
                download.process_selected_files(app, lambda *_args: False)

            self.assertIn(
                "❌ Subtitle downloads: 0 succeeded, 1 failed. See error details above.",
                [call.args[1] for call in tb_update.call_args_list],
            )


if __name__ == "__main__":
    unittest.main()
