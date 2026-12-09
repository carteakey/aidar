from __future__ import annotations

import importlib.util
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient

from aidar.db.database import get_connection

REPO = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("web_main", REPO / "web" / "main.py")
assert _spec is not None and _spec.loader is not None
web_main = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(web_main)


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_path = tmp_path / "test_aidar.db"
    conn = get_connection(db_path)
    conn.execute(
        """
        INSERT INTO scans
            (url, domain, file_path, word_count, score, label, score_json,
             scanned_at, published_date, title)
        VALUES (?, ?, NULL, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "https://example.com/post-1",
            "example.com",
            450,
            42,
            "UNCERTAIN",
            json.dumps(
                {
                    "phrases": 0.3,
                    "punctuation": 0.5,
                    "structure": 0.2,
                    "vocabulary": 0.4,
                    "tropes": 0.6,
                    "emoji": 0.0,
                }
            ),
            datetime(2026, 3, 13, 17, 0, 0, tzinfo=UTC).isoformat(),
            "2026-03-10",
            "Test Post",
        ),
    )
    scan_id = conn.execute("SELECT id FROM scans").fetchone()[0]
    conn.execute(
        """
        INSERT INTO pattern_scores
            (scan_id, pattern_id, category, raw_value, norm_score, pattern_version, pattern_hash)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (scan_id, "em_dash_overuse", "punctuation", 5.0, 0.5, "1.0.0", "abc123"),
    )
    conn.commit()
    conn.close()

    monkeypatch.setattr(web_main, "DB_PATH", str(db_path))
    return TestClient(web_main.app)


def test_index_renders(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "example.com" in r.text


def test_about_renders(client):
    r = client.get("/about")
    assert r.status_code == 200
    assert "aidar.lol" in r.text


def test_patterns_renders(client):
    r = client.get("/patterns")
    assert r.status_code == 200
    assert "em_dash_overuse" in r.text


def test_domain_page_renders(client):
    r = client.get("/domain/example.com")
    assert r.status_code == 200
    assert "example.com" in r.text
    assert "42" in r.text


def test_domain_missing_renders_404(client):
    r = client.get("/domain/not-scanned.example")
    assert r.status_code == 404
    assert "not-scanned.example" in r.text


def test_submit_empty_domain_renders_error(client):
    r = client.post("/submit", data={"domain": ""})
    assert r.status_code == 200
    assert "Enter a domain." in r.text


def test_api_and_media_routes(client):
    assert client.get("/api/leaderboard").status_code == 200
    assert client.get("/api/domain/example.com").status_code == 200
    assert client.get("/badge/example.com").status_code == 200
    assert client.get("/og/example.com").status_code == 200
