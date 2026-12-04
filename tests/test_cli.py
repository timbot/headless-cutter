"""CLI smoke tests for `cutter`."""

from contextlib import nullcontext
from pathlib import Path

import pytest
import typer
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from headless_cutter.cli import _parse_calibration_specs, _resolve_default_url, app
from headless_cutter.daemon.app import create_app
from headless_cutter.driver.controller import CameoController
from headless_cutter.driver.transport import MockTransport

runner = CliRunner()


def test_cli_offline_preflight(tmp_path: Path):
    svg = tmp_path / "badge.svg"
    svg.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="50mm" height="30mm" viewBox="0 0 50 30">'
        '<rect x="5" y="5" width="40" height="20" fill="none" stroke="black"/>'
        "</svg>",
        encoding="utf-8",
    )
    preview = tmp_path / "badge.preview.svg"
    res = runner.invoke(
        app,
        [
            "preflight",
            str(svg),
            "--local",
            "--profile",
            "vinyl-kiss-cut",
            "--weeding-box",
            "--preview-out",
            str(preview),
        ],
    )
    assert res.exit_code == 0, res.output
    assert "Valid:      True" in res.output
    assert preview.exists()
    assert "<svg" in preview.read_text(encoding="utf-8")


def test_parse_calibration_specs():
    assert _parse_calibration_specs("1:14, 1:18, 2:12, 2:16") == [
        (1, 14),
        (1, 18),
        (2, 12),
        (2, 16),
    ]
    with pytest.raises(typer.BadParameter):
        _parse_calibration_specs("badformat")
    with pytest.raises(typer.BadParameter):
        _parse_calibration_specs("12:10")
    with pytest.raises(typer.BadParameter):
        _parse_calibration_specs("2:50")


def test_cli_calibrate_against_mock_daemon(monkeypatch):
    transport = MockTransport()
    test_app = create_app(controller=CameoController(transport=transport))
    with TestClient(test_app) as client:
        monkeypatch.setattr("headless_cutter.cli._client", lambda _url: nullcontext(client))
        res = runner.invoke(
            app,
            [
                "calibrate",
                "--spec",
                "1:14,2:12",
                "--origin-x",
                "10",
                "--origin-y",
                "10",
                "--dry-run",
                "--wait",
            ],
        )
        assert res.exit_code == 0, res.output
        assert "#1  x= 10.0.. 25.0 mm  depth= 1  pressure=14" in res.output
        assert "#2  x= 30.0.. 45.0 mm  depth= 2  pressure=12" in res.output
        assert "Calibration array finished:" in res.output


def test_resolve_default_url_config_and_env(tmp_path: Path, monkeypatch):
    cfg = tmp_path / "config.yaml"
    monkeypatch.delenv("CUTTER_URL", raising=False)
    assert _resolve_default_url(cfg) == "http://localhost:8765"

    cfg.write_text("url: http://my-pi.local:8765\n", encoding="utf-8")
    assert _resolve_default_url(cfg) == "http://my-pi.local:8765"

    monkeypatch.setenv("CUTTER_URL", "http://override:9999")
    assert _resolve_default_url(cfg) == "http://override:9999"

