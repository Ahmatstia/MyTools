import struct

from fastapi.testclient import TestClient

from removebg import api
from removebg.infrastructure import pc_health


def _build_fake_nvme_log(
    *,
    critical_warning: int = 0,
    temp_c: int = 39,
    avail_spare: int = 100,
    spare_threshold: int = 10,
    pct_used: int = 5,
    read_units: int = 20_000_000,
    write_units: int = 10_000_000,
    power_cycles: int = 1500,
    power_on_hours: int = 1000,
    unsafe_shutdowns: int = 8,
    media_errors: int = 0,
    error_log_entries: int = 0,
) -> bytes:
    buf = bytearray(512)
    buf[0] = critical_warning
    struct.pack_into("<H", buf, 1, temp_c + 273)
    buf[3] = avail_spare
    buf[4] = spare_threshold
    buf[5] = pct_used
    buf[32:48] = read_units.to_bytes(16, "little")
    buf[48:64] = write_units.to_bytes(16, "little")
    buf[112:128] = power_cycles.to_bytes(16, "little")
    buf[128:144] = power_on_hours.to_bytes(16, "little")
    buf[144:160] = unsafe_shutdowns.to_bytes(16, "little")
    buf[160:176] = media_errors.to_bytes(16, "little")
    buf[176:192] = error_log_entries.to_bytes(16, "little")
    struct.pack_into("<H", buf, 200, (temp_c + 2) + 273)
    return bytes(buf)


def test_parse_nvme_health_log_extracts_crystaldiskinfo_fields():
    raw = _build_fake_nvme_log(
        temp_c=41,
        pct_used=12,
        read_units=30_000_000,
        write_units=15_000_000,
        power_cycles=50_000,
        power_on_hours=1000,
        unsafe_shutdowns=14,
        media_errors=0,
    )
    parsed = pc_health.parse_nvme_health_log(raw)
    assert parsed["supported"] is True
    assert parsed["temperature_c"] == 41
    assert parsed["temperature_sensors_c"] == [43]
    assert parsed["health_pct"] == 88
    assert parsed["percentage_used_pct"] == 12
    assert parsed["available_spare_pct"] == 100
    assert parsed["host_writes_tb"] == 7.68
    assert parsed["power_cycles"] == 50_000
    assert parsed["power_cycles_per_hour"] == 50.0
    assert parsed["power_on_hours"] == 1000
    assert parsed["unsafe_shutdowns"] == 14
    assert parsed["status"] == "good"
    assert len(parsed["attributes"]) == 14


def test_parse_nvme_health_log_flags_bad_disk_on_media_errors_or_critical_warning():
    raw = _build_fake_nvme_log(critical_warning=0x04, media_errors=3, pct_used=85)
    parsed = pc_health.parse_nvme_health_log(raw)
    assert parsed["status"] == "bad"
    assert parsed["health_pct"] == 15
    assert parsed["media_errors"] == 3
    assert parsed["warning_flags"]


def test_compute_health_audit_detects_pcie_aspm_nvme_dropout_and_low_disk_space():
    audit = pc_health.compute_health_audit(
        hardware={
            "ram_asymmetric": True,
            "ram_total_gb": 24.0,
            "ram_effective_speed_mts": 4800,
            "ram_modules": [
                {"capacity_gb": 16.0, "speed_mts": 5600},
                {"capacity_gb": 8.0, "speed_mts": 4800},
            ],
        },
        storage={
            "disks": [
                {
                    "index": 0,
                    "model": "WD Blue SN5000 1TB",
                    "drive_letters": ["D:"],
                    "smart": pc_health.parse_nvme_health_log(
                        _build_fake_nvme_log(temp_c=38, pct_used=0, power_cycles=90_000, power_on_hours=1000)
                    ),
                }
            ],
            "partitions": [{"mount": "C:", "free_gb": 35.0, "free_pct": 8.0}],
        },
        battery={"present": True, "name": "AP21D8M", "health_pct": 91.9, "wear_pct": 8.1},
        gpu={"available": True, "name": "RTX 3050", "temperature_c": 44},
        aspm={"supported": True, "ac_index": 2, "risky_for_nvme": True, "ac_label": "Maximum"},
        events=[
            {
                "time": "2026-12-22 22:38:42",
                "provider": "disk",
                "event_id": 157,
                "title": "Disk terputus mendadak",
            }
        ],
    )
    assert audit["score"] < 70
    assert any(f.get("action") == "fix_pcie_aspm" for f in audit["findings"])
    assert any(f.get("action") == "clean_cache" for f in audit["findings"])
    assert any("Flex Dual-Channel" in f["title"] for f in audit["findings"])


def test_pc_health_api_endpoints_and_security(tmp_path, monkeypatch):
    monkeypatch.setattr(pc_health, "HISTORY_FILE", tmp_path / "pc_health_history.json")
    monkeypatch.setattr(pc_health, "OUTPUTS", tmp_path / "outputs")
    monkeypatch.setattr(pc_health, "DATA_DIR", tmp_path)
    (tmp_path / "outputs" / "old-job").mkdir(parents=True)
    (tmp_path / "outputs" / "old-job" / "clip.mp4").write_bytes(b"x" * 4096)

    client = TestClient(api.app, base_url="http://127.0.0.1:7860")
    token = client.get("/api/session-token").json()["token"]
    headers = {"X-MyTools-Token": token}

    # Live telemetry works quickly and returns real CPU/RAM structure
    live = client.get("/api/pc-health/live")
    assert live.status_code == 200
    live_data = live.json()
    assert "cpu" in live_data and "ram" in live_data and "top_processes" in live_data

    # Alerts endpoint returns clean structure
    alerts = client.get("/api/pc-health/alerts")
    assert alerts.status_code == 200
    assert alerts.json()["ok"] is True

    # Unauthenticated POST actions must be rejected (403)
    assert client.post("/api/pc-health/fix-pcie-aspm").status_code == 403
    assert client.post("/api/pc-health/clean-cache").status_code == 403

    # Safe cache clean works with token and cleans stale output folder
    cleaned = client.post("/api/pc-health/clean-cache", headers=headers)
    assert cleaned.status_code == 200
    assert cleaned.json()["removed_files"] >= 1
    assert not (tmp_path / "outputs" / "old-job").exists()

    # Report export works in both Markdown and JSON
    md_rep = client.get("/api/pc-health/report?format=md")
    assert md_rep.status_code == 200
    assert "# Laporan Kesehatan Laptop" in md_rep.text
    json_rep = client.get("/api/pc-health/report?format=json")
    assert json_rep.status_code == 200
    assert "audit" in json_rep.json()
