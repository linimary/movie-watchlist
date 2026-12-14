import html
import json
import os
import socket
import sqlite3
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

REDIS_HOST = os.environ.get("REDIS_HOST", "redis")
DB_PATH = os.environ.get("DB_PATH", "/data/watchlist.db")
TEMPLATE = Path(__file__).parent / "index.html"

def init_db():
    Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS movies (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                year TEXT NOT NULL,
                poster TEXT NOT NULL,
                source TEXT NOT NULL
            )
        """)

def redis_get(key: str) -> str | None:
    try:
        payload = f"*2\r\n$3\r\nGET\r\n${len(key.encode())}\r\n{key}\r\n"
        with socket.create_connection((REDIS_HOST, 6379), timeout=1) as sock:
            sock.sendall(payload.encode("utf-8"))
            resp = sock.recv(65536).decode("utf-8", errors="replace")
        lines = resp.splitlines()
        if len(lines) >= 2 and lines[0].startswith("$") and lines[0] != "$-1":
            return lines[1]
    except Exception:
        pass
    return None

def redis_setex(key: str, seconds: int, value: str):
    try:
        ttl = str(seconds)
        payload = (
            f"*4\r\n$5\r\nSETEX\r\n"
            f"${len(key.encode())}\r\n{key}\r\n"
            f"${len(ttl)}\r\n{ttl}\r\n"
            f"${len(value.encode())}\r\n{value}\r\n"
        )
        with socket.create_connection((REDIS_HOST, 6379), timeout=1) as sock:
            sock.sendall(payload.encode("utf-8"))
            sock.recv(1024)
    except Exception:
        pass

def search_titles(query: str) -> tuple[list[dict], str]:
    clean = query.strip().lower()
    if not clean:
        return [], ""

    cache_key = "search:" + clean
    cached = redis_get(cache_key)
    if cached:
        return json.loads(cached), "⚡ Redis Cache"

    first_char = clean[0] if clean[0].isalnum() else "a"
    host = ".".join(["v3", "sg", "media-imdb", "com"])
    path = f"/suggestion/{first_char}/{urllib.parse.quote(clean)}.json"
    url = "https://" + host + path

    results = []
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=5) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        for item in payload.get("d", []):
            if not item.get("l") or not item.get("y"):
                continue
            poster = (item.get("i") or {}).get("imageUrl", "")
            if poster and "._V1_." in poster:
                poster = poster.replace("._V1_.", "._V1_UX180_.")
            results.append({
                "title": item["l"],
                "year": f"{item['y']} • {item.get('q', 'Title')}",
                "poster": poster,
            })
            if len(results) >= 5:
                break
    except Exception as e:
        print("Search error:", e, flush=True)

    if results:
        redis_setex(cache_key, 86400, json.dumps(results))
    return results, "🌐 IMDb Search"

class WatchlistHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path != "/":
            self.send_error(404)
            return

        query = urllib.parse.parse_qs(parsed.query).get("q", [""])[0].strip()
        results_html = ""
        if query:
            matches, source = search_titles(query)
            if matches:
                items = []
                for m in matches:
                    img = f'<img src="{html.escape(m["poster"])}" alt="">' if m["poster"] else '<img alt="">'
                    items.append(
                        f'<div class="movie result">{img}'
                        f'<div class="meta"><div class="title">{html.escape(m["title"])}</div>'
                        f'<div class="year">{html.escape(m["year"])}</div>'
                        f'<span class="badge">{html.escape(source)}</span></div>'
                        f'<form method="POST" action="/add" style="margin:0">'
                        f'<input type="hidden" name="title" value="{html.escape(m["title"])}">'
                        f'<input type="hidden" name="year" value="{html.escape(m["year"])}">'
                        f'<input type="hidden" name="poster" value="{html.escape(m["poster"])}">'
                        f'<input type="hidden" name="source" value="{html.escape(source)}">'
                        f'<button class="save" type="submit">+ Save</button></form></div>'
                    )
                results_html = f'<h2>Results for "{html.escape(query)}"</h2><div class="list">{"".join(items)}</div>'
            else:
                results_html = f'<p style="color:#aaa">No matches found for "{html.escape(query)}".</p>'

        with sqlite3.connect(DB_PATH) as conn:
            rows = conn.execute(
                "SELECT id, title, year, poster, source FROM movies ORDER BY id DESC"
            ).fetchall()

        cards = []
        for movie_id, title, year, poster, source in rows:
            img = f'<img src="{html.escape(poster)}" alt="">' if poster else '<img alt="">'
            cards.append(
                f'<div class="movie">{img}'
                f'<div class="meta"><div class="title">{html.escape(title)}</div>'
                f'<div class="year">{html.escape(year)}</div>'
                f'<span class="badge">{html.escape(source)}</span></div>'
                f'<form method="POST" action="/delete" style="margin:0">'
                f'<input type="hidden" name="id" value="{movie_id}">'
                f'<button class="del" type="submit">✓ Watched</button></form></div>'
            )

        saved_html = "".join(cards) or '<p style="color:#777">Your watchlist is empty — search a movie above!</p>'
        page = (
            TEMPLATE.read_text(encoding="utf-8")
            .replace("{{QUERY}}", html.escape(query))
            .replace("{{RESULTS_SECTION}}", results_html)
            .replace("{{MOVIES}}", saved_html)
            .encode("utf-8")
        )
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(page)))
        self.end_headers()
        self.wfile.write(page)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        params = urllib.parse.parse_qs(self.rfile.read(length).decode("utf-8"))

        if self.path == "/add":
            title = params.get("title", [""])[0].strip()
            year = params.get("year", [""])[0].strip()
            poster = params.get("poster", [""])[0].strip()
            source = params.get("source", ["🌐 IMDb Search"])[0].strip()
            if title:
                with sqlite3.connect(DB_PATH) as conn:
                    conn.execute(
                        "INSERT INTO movies (title, year, poster, source) VALUES (?, ?, ?, ?)",
                        (title, year, poster, source),
                    )
        elif self.path == "/delete":
            movie_id = params.get("id", [""])[0]
            if movie_id.isdigit():
                with sqlite3.connect(DB_PATH) as conn:
                    conn.execute("DELETE FROM movies WHERE id = ?", (int(movie_id),))

        self.send_response(303)
        self.send_header("Location", "/")
        self.end_headers()

    def log_message(self, format, *args):
        return

if __name__ == "__main__":
    init_db()
    port = int(os.environ.get("PORT", "8080"))
    server = HTTPServer(("0.0.0.0", port), WatchlistHandler)
    print(f"movie-watchlist listening on port {port}", flush=True)
    server.serve_forever()
