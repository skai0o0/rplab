"""Start an isolated Bến Nghé playtest on the local machine."""

import argparse
import json
import os
from pathlib import Path
import sys
import time
import webbrowser

from webui import server

SESSION_ID = "playtest_ben_nghe"
TITLE = "Bến Nghé · Chơi thử"
ROOT = Path(__file__).resolve().parents[1]
PLAYTEST_DB = ROOT / "webui" / "data" / "playtest.db"


def create_session():
    """Insert the starter scene once, including when two launchers race."""
    db = server.db
    if db.get_session(SESSION_ID):
        return
    path = ROOT / "samples" / "dai_hoc_ben_nghe_world.json"
    world = json.loads(path.read_text(encoding="utf-8"))
    pack, _ = server.rpformat.load_world(world, search_dirs=[str(path.parent / "chars")])
    state = server.rpformat.bootstrap_session(pack)
    state.update(simulation_enabled=True, simulation_revision=0, three_request_mode=True)
    for cid in ("user", "vy", "khanh"):
        state["entities"][cid]["location_id"] = "san_truong"
        state["entities"][cid].pop("transit", None)
        state["entities"][cid].pop("at_door", None)
    server.turn_pipeline._refresh_simulation_channel(pack, state)
    state = server.rpformat.sync_legacy_state(pack, state)
    now = time.time()
    with db._LOCK, db._db() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO sessions(id,mode,title,pack_json,state_json,history_json,turn_count,created_at,updated_at) "
            "VALUES (?, 'group', ?, ?, ?, ?, 0, ?, ?)",
            (SESSION_ID, TITLE, db._dumps(pack), db._dumps(state), db._dumps([]), now, now),
        )


def create_server(port):
    """Bind localhost and initialize only the dedicated playtest database."""
    httpd = server.ThreadingHTTPServer(("127.0.0.1", port), server.Handler)
    try:
        server.db.DB_PATH = str(PLAYTEST_DB)
        isolated_data = PLAYTEST_DB.parent / "playtest"
        server.db.DATA_DIR = str(isolated_data)
        server.prompts.DATA_DIR = str(isolated_data)
        server.prompts.CUSTOM_PATH = str(isolated_data / "prompts_custom.json")
        server.prompts.TRACES_DIR = str(isolated_data / "traces")
        with server.prompts._LOCK:
            server.prompts._CACHE.update(def_mtime=None, cust_mtime=None, default=None, custom={}, merged=None)
        with server.prompts._TRACE_LOCK:
            server.prompts._TRACE_MEM.clear()
            server.prompts._LAST_PREFIX.clear()
        server.db.init_db()
        create_session()
    except BaseException:
        httpd.server_close()
        raise
    return httpd


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError, ValueError):
            pass
    parser = argparse.ArgumentParser(description="Chạy bản chơi thử Bến Nghé trên máy này.")
    parser.add_argument("--port", type=int, default=7878)
    parser.add_argument("--env-file", metavar="PATH")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args(argv)
    if not 0 <= args.port <= 65535:
        parser.error("Cổng phải từ 0 đến 65535.")
    if args.env_file is not None:
        env_path = os.path.abspath(os.path.expanduser(args.env_file))
        if not os.path.isfile(env_path):
            parser.error("--env-file phải trỏ đến một file hiện có.")
        server.ENV_PATHS[:] = [env_path]
    try:
        httpd = create_server(args.port)
    except OSError as error:
        print(f"Không thể mở cổng {args.port} trên 127.0.0.1: {error}", file=sys.stderr)
        return 1
    url = f"http://127.0.0.1:{httpd.server_address[1]}/group?session_id={SESSION_ID}"
    print(f"Bản chơi thử: {url} (Ctrl+C để dừng)", flush=True)
    try:
        if not args.no_browser:
            webbrowser.open(url)
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
