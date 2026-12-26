"""Regression tests for web backend, security, MCP, CLI, concurrency, and performance audit fixes."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
import zlib
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from refs import chatapps, cli, config, doctor, index, keys, mcp_server, scan, settings, updates, works
from refs.web import app as web
from refs.web import peer

H = {"X-Refs": "1"}


@pytest.fixture
def env(tmp_path, monkeypatch):
    root = tmp_path / "Dropbox"
    (root / "papers-dump").mkdir(parents=True)
    (root / "phd/referee").mkdir(parents=True)
    (root / "private-docs").mkdir(parents=True)
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(
        'library = "papers-dump"\n'
        'other_folders = ["phd"]\n'
        'no_llm = ["phd/referee"]\n'
        'exclude_paths = ["private-docs"]\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("REFS_BASE_FOLDER", str(root))
    monkeypatch.setenv("REFS_INDEX_DB", str(tmp_path / "index.db"))
    monkeypatch.setenv("REFS_CONFIG", str(cfg_path))
    ran: list[list[str]] = []

    class Done:
        returncode, stdout, stderr = 0, "Added it", ""

    monkeypatch.setattr(web.subprocess, "run", lambda cmd, **_: ran.append(cmd) or Done())
    cfg = config.load()
    conn = index.connect(cfg)
    scan.scan(cfg, conn)
    conn.close()
    client = TestClient(web.create_app(watch=False))
    return SimpleNamespace(root=root, cfg=cfg, cfg_path=cfg_path, client=client, ran=ran, tmp_path=tmp_path)


def _add_work(cfg: config.Config, citekey: str = "berry1995auto", title: str = "Automobile Prices") -> dict:
    wdir = works.works_dir(cfg)
    wdir.mkdir(parents=True, exist_ok=True)
    work = {
        "schema": 1,
        "id": f"w-{citekey}",
        "citekey": citekey,
        "created": "2026-01-01T00:00:00+00:00",
        "files": [],
        "keys": [citekey],
        "aliases": [],
        "bib_keys": {},
        "description": "Demand estimation in auto markets.",
        "tags": ["industrial organization"],
        "meta": {
            "kind": "paper",
            "title": title,
            "year": 1995,
            "venue": "Econometrica",
            "authors": [{"given": "S.", "family": "Berry"}],
            "status": "verified",
            "doi": "10.2307/2171802",
        },
        "user": {},
    }
    (wdir / f"{work['id']}.json").write_text(json.dumps(work), encoding="utf-8")
    return work


# --- 1. Upload size limits (413) & capture-form cid validation -------------------------------

def test_upload_routes_enforce_max_body_size(env, monkeypatch):
    monkeypatch.setattr(web, "MAX_PDF_UPLOAD", 32)
    key = env.client.get("/api/bookmarklet").json()["token"]
    big_pdf = b"%PDF-1.7 " + b"x" * 64

    r1 = env.client.post("/api/capture-upload?cid=big1", content=big_pdf,
                         headers={"Origin": "https://example.org", "X-Refs-Token": key})
    assert r1.status_code == 413

    r2 = env.client.post("/api/capture-raw?cid=big2", content=big_pdf,
                         headers={**H, "X-Refs-Token": key})
    assert r2.status_code == 413

    r3 = env.client.post("/capture-form", data={"token": key, "cid": "big3"},
                         files={"pdf": ("a.pdf", big_pdf, "application/pdf")},
                         follow_redirects=False)
    assert r3.status_code == 413

    r4 = env.client.post("/api/upload?name=big.pdf", content=big_pdf, headers=H)
    assert r4.status_code == 413


def test_capture_form_rejects_malicious_cid_and_encodes_redirect(env):
    key = env.client.get("/api/bookmarklet").json()["token"]
    for bad_cid in ("abc&add=evil", "abc\r\nX-Injected: 1", "../etc", "has space"):
        resp = env.client.post(
            "/capture-form",
            data={"token": key, "cid": bad_cid, "url": "https://example.org/p.pdf"},
            files={"pdf": ("p.pdf", b"%PDF-1.7 ok", "application/pdf")},
            follow_redirects=False,
        )
        assert resp.status_code == 400, bad_cid

    good = env.client.post(
        "/capture-form",
        data={"token": key, "cid": "valid_cid-123", "url": "https://example.org/p.pdf"},
        files={"pdf": ("p.pdf", b"%PDF-1.7 ok", "application/pdf")},
        follow_redirects=False,
    )
    assert good.status_code == 303
    assert good.headers["location"] == "/capture?cid=valid_cid-123"


# --- 2. Cross-site GET, Sec-Fetch-Site, X-Refs, Origin port, query tokens, nosniff -----------

def test_cross_site_sec_fetch_and_ask_and_onboarding_guards(env):
    # Cross-site Sec-Fetch-Site and subresource Sec-Fetch-Dest blocked on /api/*
    assert env.client.get("/api/search", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert env.client.get("/api/search", headers={"Sec-Fetch-Site": "same-site"}).status_code == 403
    assert env.client.get("/api/search", headers={"Sec-Fetch-Dest": "image"}).status_code == 403
    assert env.client.get("/api/search", headers={"Referer": "https://evil.example/page"}).status_code == 403

    # /api/search with ask != "off" requires X-Refs: 1 or Sec-Fetch-Site: same-origin
    assert env.client.get("/api/search?q=auto&ask=auto").status_code == 403
    assert env.client.get("/api/search?q=auto&ask=auto", headers=H).status_code == 200
    assert env.client.get("/api/search?q=auto&ask=auto", headers={"Sec-Fetch-Site": "same-origin"}).status_code == 200

    # Once set up, /api/onboarding/survey and /api/onboarding/zotero are disabled (403)
    assert env.client.get("/api/onboarding/survey", params={"root": str(env.root)}).status_code == 403
    assert env.client.get("/api/onboarding/zotero", params={"folder": str(env.root)}).status_code == 403

    # /api/citations and /api/ris require X-Refs: 1
    assert env.client.post("/api/citations", json={"style": "apa", "work_ids": []}).status_code == 403
    assert env.client.post("/api/ris", json={"work_ids": []}).status_code == 403
    assert env.client.post("/api/citations", json={"style": "apa", "work_ids": []}, headers=H).status_code == 200
    assert env.client.post("/api/ris", json={"work_ids": []}, headers=H).status_code == 200

    # X-Content-Type-Options: nosniff on API and /file responses
    assert env.client.get("/api/search").headers.get("x-content-type-options") == "nosniff"


def test_origin_port_matching_and_header_only_capture_tokens(env):
    assert web._refs_origin("http://localhost:8377", 8377) is True
    assert web._refs_origin("http://refs.localhost:8377", 8377) is True
    assert web._refs_origin("http://localhost:3000", 8377) is False
    assert web._refs_origin("http://127.0.0.1:9999", 8377) is False
    assert web._refs_origin("https://evil.com:8377", 8377) is False

    # Port-matched client on 127.0.0.1:8377 rejects another local app on port 3000 on /api/capture-status
    port_client = TestClient(web.create_app(watch=False), base_url="http://127.0.0.1:8377")
    key = port_client.get("/api/bookmarklet").json()["token"]
    wrong_port = port_client.get("/api/capture-status/missing", headers={"Origin": "http://localhost:3000"})
    assert wrong_port.status_code == 403
    same_port = port_client.get("/api/capture-status/missing", headers={"Origin": "http://localhost:8377"})
    assert same_port.status_code == 200

    # ?token= query param is rejected on /api/capture-upload and /api/capture-raw (header required)
    assert env.client.post(f"/api/capture-upload?cid=q1&token={key}", content=b"%PDF-1.7 x",
                           headers={"Origin": "https://example.org"}).status_code == 403
    assert env.client.post(f"/api/capture-raw?cid=q2&token={key}", content=b"%PDF-1.7 x",
                           headers=H).status_code == 403


def test_local_only_runs_before_same_site_and_library_there(env):
    remote = TestClient(web.create_app(watch=False), client=("203.0.113.5", 44444))
    resp = remote.post("/api/scan", headers={"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"})
    assert resp.status_code == 403
    assert "only answers this computer" in resp.text


# --- 3. .bib validation in collections_new and collections_append_bib ------------------------

def test_bib_file_validation_enforced_even_when_bib_live_false(env):
    for bad in ("~/.zshrc", "~/.ssh/authorized_keys", "../escape.bib", str(env.root)):
        r = env.client.post("/api/collections/new", headers=H,
                            json={"name": "secproj", "bib_file": bad, "bib_live": False})
        assert r.status_code == 400, bad

    # Even if a malicious non-.bib path were manually written to collections.json, append-bib rejects it
    col_file = env.cfg.absolute(env.cfg.state_dir) / "collections.json"
    col_file.parent.mkdir(parents=True, exist_ok=True)
    col_file.write_text(json.dumps({"schema": 1, "collections": {"evil": {"bib_file": "~/.zshrc"}}}), encoding="utf-8")
    r = env.client.post("/api/collections/append-bib", headers=H, json={"name": "evil"})
    assert r.status_code == 400


# --- 4. web/peer.py fail-closed UID & macOS lsof ---------------------------------------------

def test_peer_fail_closed_and_loopback_validation(monkeypatch):
    # Fail closed on Linux when lookup returns None
    monkeypatch.setattr(peer.sys, "platform", "linux")
    monkeypatch.setattr(peer, "_linux", lambda *_: None)
    assert peer.mine(12345, 8377) is False

    # Fail closed on macOS when sysctl fails and lsof times out or errors
    monkeypatch.setattr(peer.sys, "platform", "darwin")
    monkeypatch.setattr(peer, "_mac", lambda *_: None)

    def raise_timeout(*_, **__):
        raise subprocess.TimeoutExpired("lsof", 5)

    monkeypatch.setattr(peer.subprocess, "run", raise_timeout)
    assert peer.mine(12345, 8377) is False

    # macOS lsof requires "->" and both local :port and remote loopback :server_port
    def fake_lsof(stdout: str):
        return lambda *_, **__: SimpleNamespace(returncode=0, stdout=stdout)

    monkeypatch.setattr(peer.subprocess, "run", fake_lsof("p100\nn*:12345\n"))
    assert peer._lsof(12345, 8377) is False

    monkeypatch.setattr(peer.subprocess, "run", fake_lsof("p100\nn127.0.0.1:12345->127.0.0.1:9999\n"))
    assert peer._lsof(12345, 8377) is False

    monkeypatch.setattr(peer.subprocess, "run", fake_lsof("p100\nn127.0.0.1:12345->127.0.0.1:8377\n"))
    assert peer._lsof(12345, 8377) is True

    monkeypatch.setattr(peer.subprocess, "run", fake_lsof("p100\nn[::1]:12345->[::1]:8377\n"))
    assert peer._lsof(12345, 8377) is True


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux /proc/net/tcp check")
def test_peer_linux_real_loopback_socket():
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    srv_port = srv.getsockname()[1]
    cli_sock = socket.create_connection(("127.0.0.1", srv_port))
    conn, _ = srv.accept()
    try:
        cli_port = cli_sock.getsockname()[1]
        assert peer.mine(cli_port, srv_port) is True
        assert peer._is_loopback_hex("0100007F") is True
        assert peer._is_loopback_hex("0101A8C0") is False
    finally:
        conn.close()
        cli_sock.close()
        srv.close()


# --- 5. CLI arg injection, /api/capture URL scheme, private folders, minus rewriting ---------

def test_start_add_prevents_cli_flag_injection_and_capture_checks_scheme(env):
    key = env.client.get("/api/bookmarklet").json()["token"]
    # Non-http(s) URL rejected on /api/capture
    bad = env.client.post("/api/capture", headers=H, json={"token": key, "url": "/etc/passwd"})
    assert bad.status_code == 400
    bad_file = env.client.post("/api/capture", headers=H, json={"token": key, "url": "file:///tmp/x.pdf"})
    assert bad_file.status_code == 400

    # Leading-dash values in /api/add use --flag=value and "--"
    r = env.client.post("/api/add", headers=H, json={
        "thing": "--queue",
        "doi": "--appendix-of",
        "collections": ["--no-page"],
    })
    assert r.status_code == 200
    job_id = r.json()["job"]
    for _ in range(100):
        if env.client.get(f"/api/job/{job_id}").json()["state"] != "running":
            break
        time.sleep(0.01)
    assert len(env.ran) == 1
    cmd = env.ran[0]
    assert "--" in cmd and cmd[cmd.index("--") + 1] == "--queue"
    assert "--doi=--appendix-of" in cmd
    assert "--to=--no-page" in cmd


def test_cli_add_rejects_private_folders_and_handles_collisions_and_minus_args(env, tmp_path, monkeypatch, capsys):
    secret = env.root / "phd/referee/secret.pdf"
    secret.write_bytes(b"%PDF-1.7 secret")
    excluded = env.root / "private-docs/visa.pdf"
    excluded.write_bytes(b"%PDF-1.7 private")

    assert cli.main(["add", str(secret)]) == 1
    assert "private or excluded" in capsys.readouterr().err
    assert not (env.root / "papers-dump/secret.pdf").exists()

    assert cli.main(["add", str(excluded)]) == 1
    assert "private or excluded" in capsys.readouterr().err
    assert not (env.root / "papers-dump/visa.pdf").exists()

    # Filename collision in cmd_add picks a free name instead of silently reusing existing file
    existing = env.root / "papers-dump/paper.pdf"
    existing.write_bytes(b"%PDF-1.7 old")
    incoming_dir = tmp_path / "incoming"
    incoming_dir.mkdir()
    incoming = incoming_dir / "paper.pdf"
    incoming.write_bytes(b"%PDF-1.7 new")
    seen_paths: list[str] = []

    def fake_ingest(cfg, conn, items, **_):
        seen_paths.extend(rel for rel, _ in items)
        return [SimpleNamespace(rel=items[0][0], read=None, skipped="test", work=None)]

    monkeypatch.setattr("refs.ingest.ingest", fake_ingest)
    cli.main(["add", str(incoming)])
    assert existing.read_bytes() == b"%PDF-1.7 old"
    assert (env.root / "papers-dump/paper-2.pdf").read_bytes() == b"%PDF-1.7 new"
    assert seen_paths == ["papers-dump/paper-2.pdf"]

    # Minus-to-Unicode rewriting must NOT mangle option values (--note=-todo) or non-query commands (`add`)
    captured: list[object] = []
    monkeypatch.setattr(cli, "cmd_add", lambda args: captured.append(args) or 0)
    assert cli.main(["add", "--doi=-foo", "--", "-paper.pdf"]) == 0
    assert captured[-1].doi == "-foo" and captured[-1].thing == "-paper.pdf"

    monkeypatch.setattr(cli, "cmd_queue", lambda args: captured.append(args) or 0)
    assert cli.main(["queue", "blp", "--note=-todo"]) == 0
    assert captured[-1].note == "-todo"

    monkeypatch.setattr(cli, "cmd_find", lambda args: captured.append(args) or 0)
    assert cli.main(["find", "demand", "-survey"]) == 0
    assert captured[-1].query == ["demand", "\u2212survey"]


# --- 6. chatapps.py secure temp file permissions ---------------------------------------------

def test_chatapps_connect_chatgpt_creates_0600_without_toctou(tmp_path, monkeypatch):
    codex_dir = tmp_path / "codex"
    monkeypatch.setenv("CODEX_HOME", str(codex_dir))
    open_calls: list[tuple[int, int]] = []
    real_open = os.open

    def spy_open(path, flags, mode=0o777, *args, **kwargs):
        if str(path).endswith(".refs.tmp"):
            open_calls.append((flags, mode))
        return real_open(path, flags, mode, *args, **kwargs)

    monkeypatch.setattr(os, "open", spy_open)
    chatapps.connect_chatgpt(True)
    cfg_file = codex_dir / "config.toml"
    assert cfg_file.is_file()
    assert (cfg_file.stat().st_mode & 0o777) == 0o600
    assert open_calls and (open_calls[0][0] & (os.O_CREAT | os.O_EXCL)) == (os.O_CREAT | os.O_EXCL)
    assert open_calls[0][1] == 0o600
    assert not list(codex_dir.glob("*.refs.tmp"))


# --- 7. mcp_server.py stale-index privacy & bounded decompression/output ---------------------

def test_mcp_search_in_paper_blocks_moved_pdf_and_read_paper_streams_and_caps_notes(env, monkeypatch):
    pdf_path = env.root / "papers-dump/sullivan.pdf"
    pdf_path.write_bytes(b"%PDF-1.7 sullivan")
    work = _add_work(env.cfg, "sullivan2020split", "Split Apart")
    conn = index.connect(env.cfg)
    scan.scan(env.cfg, conn)
    h = conn.execute("SELECT hash FROM paths WHERE path=?", ("papers-dump/sullivan.pdf",)).fetchone()["hash"]
    work["files"] = [h]
    (works.works_dir(env.cfg) / f"{work['id']}.json").write_text(json.dumps(work), encoding="utf-8")
    scan.scan(env.cfg, conn)
    # Insert 20 pages of compressed text
    conn.execute("INSERT OR REPLACE INTO texts_done (hash, version, pages, why) VALUES (?, 1, 20, NULL)", (h,))
    for p in range(1, 21):
        txt = f"Page {p}: price competition and superpremium gelato. " + ("x" * 600)
        blob = zlib.compress(txt.encode())
        cur = conn.execute("INSERT INTO texts (hash, page, reference, body) VALUES (?, ?, 0, ?)", (h, p, blob))
        conn.execute("INSERT INTO texts_index (rowid, body) VALUES (?, ?)", (cur.lastrowid, txt))
    conn.commit()
    conn.close()

    # Streaming read_paper stops decompressing once MOST_TEXT is reached
    monkeypatch.setattr(mcp_server, "MOST_TEXT", 1500)
    decompress_count = 0
    real_decompress = zlib.decompress

    def counting_decompress(data):
        nonlocal decompress_count
        decompress_count += 1
        return real_decompress(data)

    monkeypatch.setattr(mcp_server.zlib, "decompress", counting_decompress)
    text_out = mcp_server.read_paper("sullivan2020split", 1, 20)
    assert "[page 2]" in text_out and "[page 4]" not in text_out
    assert decompress_count <= 4  # did NOT decompress all 20 pages

    # search_in_paper succeeds while PDF is at indexed path
    assert "price competition" in mcp_server.search_in_paper("sullivan2020split", "price competition")

    # Cap user_note and user_highlights in get_paper
    notes_dir = env.tmp_path / "notes"
    notes_dir.mkdir()
    env.cfg_path.write_text(
        env.cfg_path.read_text() + f'chat_notes = true\nnotes_folder = "{notes_dir}"\n',
        encoding="utf-8",
    )
    (notes_dir / "sullivan2020split.md").write_text("---\ncitekey: sullivan2020split\n---\n" + ("N" * 5000), encoding="utf-8")
    work["user"]["highlights"] = [{"page": i, "quote": "Q" * 400, "comment": "C" * 100} for i in range(1, 15)]
    (works.works_dir(env.cfg) / f"{work['id']}.json").write_text(json.dumps(work), encoding="utf-8")
    paper = json.loads(mcp_server.get_paper("sullivan2020split"))
    assert paper["user_note"].endswith("[truncated]")
    assert paper["user_highlights"][-1]["truncated"] is True

    # Move PDF into private folder without rescanning -> search_in_paper & inside-only search_library must NOT leak
    pdf_path.rename(env.root / "phd/referee/sullivan.pdf")
    with pytest.raises(Exception, match="not where it was"):
        mcp_server.search_in_paper("sullivan2020split", "price competition")
    lib_hit = json.loads(mcp_server.search_library("superpremium gelato"))
    assert lib_hit["papers"] == []


# --- 8. Concurrency, settings NaN/Inf, 500 fixes, dates(), doctor.py -------------------------

def test_settings_rejects_nan_inf_and_serializes_concurrent_saves(env):
    for bad in (float("nan"), float("inf"), float("-inf"), "nan", "inf"):
        with pytest.raises(settings.SettingError):
            settings.normalize("read_monthly_cap", bad, env.cfg)
        with pytest.raises(settings.SettingError):
            settings.normalize("ask_monthly_cap", bad, env.cfg)

    errors: list[Exception] = []

    def worker(changes: dict) -> None:
        try:
            for _ in range(5):
                settings.save(changes, env.cfg_path)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    t1 = threading.Thread(target=worker, args=({"theme": "bondi"},))
    t2 = threading.Thread(target=worker, args=({"ask_monthly_cap": 12.5},))
    t1.start()
    t2.start()
    t1.join()
    t2.join()
    assert not errors
    loaded = config.load(env.cfg_path)
    assert loaded.theme == "bondi" and loaded.ask_monthly_cap == 12.5


def test_keys_openalex_cache_and_updates_locking(env, monkeypatch):
    # OpenAlex cache reads/writes guarded under _key_lock (load unpatched keys module since conftest stubs it)
    import importlib.util

    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    spec = importlib.util.spec_from_file_location("refs._keys_real", keys.__file__)
    real_keys = importlib.util.module_from_spec(spec)
    real_keys.__package__ = "refs"
    spec.loader.exec_module(real_keys)
    store: dict[str, str | None] = {}

    class FakeKeyring:
        class errors:
            class KeyringError(Exception):
                pass
            class PasswordDeleteError(KeyringError):
                pass

        @staticmethod
        def set_password(_svc, acct, val):
            store[acct] = val

        @staticmethod
        def delete_password(_svc, acct):
            store.pop(acct, None)

        @staticmethod
        def get_password(_svc, acct):
            return store.get(acct)

    monkeypatch.setattr(real_keys, "_load_keyring", lambda: FakeKeyring)
    real_keys.invalidate_cache()
    assert real_keys.get_openalex_key() is None
    real_keys.set_openalex_key("oa-secret-123456")
    assert real_keys.get_openalex_key() == "oa-secret-123456"
    real_keys.invalidate_cache()
    assert real_keys.get_openalex_key() == "oa-secret-123456"
    real_keys.set_openalex_key(None)
    assert real_keys.get_openalex_key() is None

    # updates.ignore & updates.apply serialized via records.turn
    work = _add_work(env.cfg, "wp2024test", "Working Paper")
    updates.ignore(env.cfg, work["id"], "10.1257/aer.20240001")
    reloaded = works.load_one(env.cfg, work["id"])
    assert "10.1257/aer.20240001" in reloaded["user"]["ignored_updates"]
    applied = updates.apply(env.cfg, work["id"], {"title": "Published Title", "year": 2025, "venue": "AER", "source": "crossref"})
    assert applied["meta"]["title"] == "Published Title" and applied["meta"]["year"] == 2025


def test_500_fixes_and_upload_filename_sanitization_and_zero_stat_dates(env, monkeypatch):
    # /file returns 404 (not 500) when indexed file was deleted on disk
    p = env.root / "papers-dump/gone.pdf"
    p.write_bytes(b"%PDF-1.7 gone")
    conn = index.connect(env.cfg)
    scan.scan(env.cfg, conn)
    conn.close()
    p.unlink()
    assert env.client.get("/file", params={"path": "papers-dump/gone.pdf"}).status_code == 404

    # /api/work/{id}/edit returns 400 (not 500) on invalid year
    work = _add_work(env.cfg, "badyear1995", "Bad Year")
    assert env.client.post(f"/api/work/{work['id']}/edit", headers=H,
                           json={"fields": {"year": "not-a-year"}}).status_code == 400

    # /api/settings returns 400 (not 500) when zotero_import omits folder
    assert env.client.post("/api/settings", headers=H,
                           json={"changes": {}, "zotero_import": {}}).status_code == 400

    # /api/upload strips leading dots and caps filename length
    r_dot = env.client.post("/api/upload", params={"name": "...hidden.pdf"}, content=b"%PDF-1.7 dot", headers=H)
    assert r_dot.status_code == 200
    assert (env.root / "papers-dump/hidden.pdf").is_file()

    long_name = "a" * 300 + ".pdf"
    r_long = env.client.post("/api/upload", params={"name": long_name}, content=b"%PDF-1.7 long", headers=H)
    assert r_long.status_code == 200
    long_files = list((env.root / "papers-dump").glob("a*.pdf"))
    assert long_files and len(long_files[0].name) <= 184

    # dates() in /api/search uses indexed birthtime/mtime without calling os.stat() on PDFs
    keep_pdf = env.root / "papers-dump/indexed.pdf"
    keep_pdf.write_bytes(b"%PDF-1.7 indexed")
    conn = index.connect(env.cfg)
    scan.scan(env.cfg, conn)
    h = conn.execute("SELECT hash FROM paths WHERE path=?", ("papers-dump/indexed.pdf",)).fetchone()["hash"]
    work["files"] = [h]
    (works.works_dir(env.cfg) / f"{work['id']}.json").write_text(json.dumps(work), encoding="utf-8")
    scan.scan(env.cfg, conn)
    conn.close()

    real_stat = os.stat
    pdf_stats: list[str] = []

    def spy_stat(path, *args, **kwargs):
        s = os.fspath(path)
        if str(s).endswith("indexed.pdf"):
            pdf_stats.append(str(s))
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(web.os, "stat", spy_stat)
    res = env.client.get("/api/search").json()
    assert any(i["work_id"] == work["id"] and i["modified_at"] is not None for i in res["items"])
    assert pdf_stats == []


def test_doctor_calls_status_once_and_uninstalls_old_chatgpt(env, monkeypatch):
    status_calls = 0

    def spy_status(port):
        nonlocal status_calls
        status_calls += 1
        return {"generation": 1, "blocked": []}

    monkeypatch.setattr(doctor, "_status", spy_status)
    monkeypatch.setattr("refs.keys.api_key_status", lambda *_: "missing")
    monkeypatch.setattr("refs.keys.openalex_status", lambda: "missing")
    monkeypatch.setattr("refs.service.is_loaded", lambda: True)
    monkeypatch.setattr("refs.service.outdated", lambda: False)
    doctor.checks(online=True)
    assert status_calls == 1

    # "old" ChatGPT MCP entries are included in leftovers
    monkeypatch.setattr(chatapps, "chatgpt_status", lambda: "old")
    monkeypatch.setattr("refs.keys.stored_api_keys", list)
    items = doctor.leftovers(env.cfg, keep_settings=True, keep_key=True)
    assert any(what == doctor.CHATGPT for what, _ in items)
