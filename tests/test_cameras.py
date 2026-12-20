"""Lista de cámaras en Windows (dshow): formatos de log de FFmpeg antiguos y nuevos."""

from app.core.video.sources import _log_lines, parse_dshow

I = 32  # AV_LOG_INFO


def test_ffmpeg5_fragmented_log():
    # FFmpeg >= 5 escribe nombre, tipo y salto de línea en llamadas separadas
    logs = [(I, "dshow", '"Integrated Camera"'), (I, "dshow", " (video)"), (I, "dshow", "\n"),
            (I, "dshow", '  Alternative name "@device_pnp_\\\\?\\usb#vid_04f2&pid_b6d9#0001#{65e8773d}\\global"\n'),
            (I, "dshow", '"Cámara Logitech C920"'), (I, "dshow", " (video)"), (I, "dshow", "\n"),
            (I, "dshow", '  Alternative name "@device_pnp_logi"\n'),
            (I, "dshow", '"Micrófono (Realtek)"'), (I, "dshow", " (audio)"), (I, "dshow", "\n"),
            (I, "dshow", '  Alternative name "@device_cm_{33D9A762}\\wave_{1}"\n'),
            (I, "dshow", '"OBS Virtual Camera"'), (I, "dshow", " (none)"), (I, "dshow", "\n")]
    devs = parse_dshow(_log_lines(logs))
    assert devs == [("Integrated Camera", "@device_pnp_\\\\?\\usb#vid_04f2&pid_b6d9#0001#{65e8773d}\\global"),
                    ("Cámara Logitech C920", "@device_pnp_logi")]


def test_old_sectioned_log():
    lines = ["DirectShow video devices (some may be both video and audio devices)",
             '"USB2.0 HD UVC WebCam"', '    Alternative name "@device_pnp_uvc"',
             "DirectShow audio devices", '"Microphone Array (Realtek)"', '    Alternative name "@device_cm_mic"']
    assert parse_dshow(lines) == [("USB2.0 HD UVC WebCam", "@device_pnp_uvc")]


def test_no_cameras():
    assert parse_dshow(_log_lines([(I, "dshow", "Could not enumerate video devices (or none found).\n")])) == []
    assert parse_dshow([]) == []
