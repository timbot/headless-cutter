"""End-to-end FastAPI daemon tests using MockTransport."""

import time

from fastapi.testclient import TestClient

from headless_cutter.daemon.app import create_app
from headless_cutter.driver.controller import CameoController
from headless_cutter.driver.transport import MockTransport

SAMPLE_SVG = """<svg xmlns="http://www.w3.org/2000/svg" width="60mm" height="60mm" viewBox="0 0 60 60">
  <circle cx="30" cy="30" r="15" fill="none" stroke="black" />
</svg>"""


def _make_client():
    transport = MockTransport(firmware="CAMEO 5 ALPHA V1.04", tool_setup="2,0")
    controller = CameoController(transport=transport)
    app = create_app(controller=controller)
    return TestClient(app), transport


def test_health_status_and_profiles():
    client, _ = _make_client()
    with client:
        h = client.get("/health")
        assert h.status_code == 200
        assert h.json()["backend"] == "mock"

        st = client.get("/status")
        assert st.status_code == 200
        data = st.json()
        assert data["connected"] is True
        assert data["state"] == "ready"
        assert data["vendor_id"] == "0x3844"
        assert data["product_id"] == "0x0001"
        assert data["firmware_version"] == "CAMEO 5 ALPHA V1.04"
        assert data["tools"][0]["tool_name"] == "autoblade"

        profs = client.get("/profiles")
        assert profs.status_code == 200
        names = {p["name"] for p in profs.json()}
        assert {"vinyl-kiss-cut", "htv-mirror", "pen-sketch"}.issubset(names)


def test_job_staging_confirm_and_gpgl_execution():
    client, transport = _make_client()
    with client:
        # Stage job (require_confirm=True by default)
        r = client.post(
            "/jobs",
            json={
                "name": "circle-decal",
                "svg": SAMPLE_SVG,
                "profile": "vinyl-kiss-cut",
            },
        )
        assert r.status_code == 201
        job = r.json()
        assert job["status"] == "pending_confirmation"
        job_id = job["id"]

        # Confirm and wait briefly for worker thread to complete
        rc = client.post(f"/jobs/{job_id}/confirm")
        assert rc.status_code == 200
        assert rc.json()["status"] in ("queued", "running", "completed")

        for _ in range(40):
            cur = client.get(f"/jobs/{job_id}").json()
            if cur["status"] == "completed":
                break
            time.sleep(0.05)

        assert cur["status"] == "completed"
        assert cur["gpgl_byte_count"] > 0

        tx = transport.transcript()
        assert b"TG1\x03" in tx
        assert b"TF2,1\x03" in tx  # AutoBlade depth 2 (calibrated vinyl-kiss-cut)
        assert b"FX12,1\x03" in tx
        assert b"D" in tx


def test_job_cancel_and_bounds_rejection():
    client, _ = _make_client()
    with client:
        # Out-of-bounds rejected with 422
        bad = client.post(
            "/jobs",
            json={
                "name": "too-wide",
                "paths_mm": [[(0.0, 0.0), (500.0, 0.0)]],
                "profile": "vinyl-kiss-cut",
            },
        )
        assert bad.status_code == 422

        # Stage and cancel
        staged = client.post(
            "/jobs",
            json={"name": "cancel-me", "svg": SAMPLE_SVG, "profile": "vinyl-kiss-cut"},
        ).json()
        cancelled = client.post(f"/jobs/{staged['id']}/cancel")
        assert cancelled.status_code == 200
        assert cancelled.json()["status"] == "cancelled"


def test_trace_bounds_never_emits_draw_commands():
    client, transport = _make_client()
    with client:
        transport.clear_log()
        r = client.post(
            "/machine/trace-bounds",
            json={"svg": SAMPLE_SVG, "profile": "vinyl-kiss-cut", "passes": 1},
        )
        assert r.status_code == 200
        assert r.json()["status"] == "traced"

        tx = transport.transcript()
        # Split into individual ETX-delimited commands and confirm no D (pen-down) command was sent
        cmds = [c for c in tx.split(b"\x03") if c]
        assert any(c.startswith(b"M") for c in cmds)
        assert not any(c.startswith(b"D") for c in cmds)
        assert not any(c.startswith(b"TF") for c in cmds)
