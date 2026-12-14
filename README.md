# Movie Watchlist 🎬

A lightweight containerized web app to search movies and TV shows, preview results with posters and release years, and save a personal watchlist.

## Stack
- **Web App (`python:3.12-alpine`):** Built with Python's standard library (`http.server`, `sqlite3`, `socket`, `urllib`) with zero external dependencies.
- **Database (SQLite):** Stores saved watchlist entries on a persistent Docker named volume (`sqlite-data:/data`).
- **Cache (`redis:alpine`):** Caches external search lookups for 24 hours so repeated searches load instantly.

## Run with Docker Compose

```bash
docker compose up -d
```

Open `http://localhost:8080` in your browser.

To stop the containers while keeping your saved watchlist:
```bash
docker compose down
```

To stop and wipe all stored data:
```bash
docker compose down -v
```
