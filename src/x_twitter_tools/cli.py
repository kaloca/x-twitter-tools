from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

API_URL = "https://api.x.com/2/tweets/search/all"
ARCHIVE_START = "2006-03-21T00:00:00Z"
EMPTY_PAGES_BEFORE_COMPLETE = 3
POST_FIELDS = ",".join(
    [
        "attachments",
        "author_id",
        "context_annotations",
        "conversation_id",
        "created_at",
        "edit_controls",
        "edit_history_tweet_ids",
        "entities",
        "geo",
        "id",
        "in_reply_to_user_id",
        "lang",
        "note_tweet",
        "possibly_sensitive",
        "public_metrics",
        "referenced_tweets",
        "reply_settings",
        "text",
        "withheld",
    ]
)


class XApiError(RuntimeError):
    pass


def load_dotenv(path: Path = Path(".env")) -> None:
    """Load a small, conventional .env file without overriding exported vars."""
    if not path.is_file():
        return
    for number, raw_line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        if "=" not in line:
            raise RuntimeError(f"{path}:{number}: expected KEY=VALUE")
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        os.environ.setdefault(key, value)


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="xtools", description="Tools for the official X API")
    root.add_argument("--version", action="version", version="%(prog)s 0.1.0")
    commands = root.add_subparsers(dest="command", required=True)
    fetch = commands.add_parser("fetch", help="fetch every available post by an account")
    fetch.add_argument("username", help="X username, with or without @")
    fetch.add_argument("-o", "--output", type=Path, help="output JSONL path")
    fetch.add_argument("--start-time", default=ARCHIVE_START, help="oldest RFC 3339 timestamp")
    fetch.add_argument("--end-time", help="newest RFC 3339 timestamp")
    fetch.add_argument("--exclude-replies", action="store_true")
    fetch.add_argument("--exclude-reposts", action="store_true")
    fetch.add_argument("--max-posts", type=int, help="stop after this many posts")
    fetch.add_argument("--restart", action="store_true", help="replace existing output")
    return root


def query_for(args: argparse.Namespace, username: str) -> str:
    parts = [f"from:{username}"]
    if args.exclude_replies:
        parts.append("-is:reply")
    if args.exclude_reposts:
        parts.append("-is:retweet")
    return " ".join(parts)


def signature(query: str, start_time: str | None, end_time: str | None) -> str:
    value = json.dumps(
        {"query": query, "start_time": start_time, "end_time": end_time, "fields": POST_FIELDS},
        sort_keys=True,
    )
    return hashlib.sha256(value.encode()).hexdigest()


def read_posts(path: Path) -> set[str]:
    ids: set[str] = set()
    if not path.exists():
        return ids
    with path.open(encoding="utf-8") as stream:
        for number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                ids.add(str(json.loads(line)["id"]))
            except (json.JSONDecodeError, KeyError) as exc:
                raise RuntimeError(f"{path}:{number}: invalid exported post: {exc}") from exc
    return ids


def read_state(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Invalid checkpoint {path}: {exc}") from exc


def write_state(path: Path, state: dict[str, Any]) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(path)


def api_error(body: bytes) -> str:
    text = body.decode(errors="replace")
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return text[:1000]
    return str(payload.get("detail") or payload.get("title") or payload.get("errors") or text[:1000])


def fetch_page(api_key: str, params: dict[str, str], attempts: int = 8) -> tuple[dict[str, Any], dict[str, str]]:
    url = f"{API_URL}?{urllib.parse.urlencode(params)}"
    for attempt in range(1, attempts + 1):
        request = urllib.request.Request(
            url,
            headers={"Authorization": f"Bearer {api_key}", "User-Agent": "xtools/0.1.0"},
        )
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                headers = {key.lower(): value for key, value in response.headers.items()}
                return json.load(response), headers
        except urllib.error.HTTPError as exc:
            body = exc.read()
            if exc.code == 429:
                reset = exc.headers.get("x-rate-limit-reset")
                delay = max(1, int(reset) - int(time.time()) + 2) if reset and reset.isdigit() else min(60 * attempt, 900)
                print(f"Rate limited; waiting {delay}s (Ctrl-C is safe).", file=sys.stderr)
                time.sleep(delay)
                continue
            if 500 <= exc.code < 600 and attempt < attempts:
                delay = min(2**attempt + random.random(), 60)
                print(f"X returned HTTP {exc.code}; retrying in {delay:.1f}s.", file=sys.stderr)
                time.sleep(delay)
                continue
            hint = " Check Full-Archive Search access and credits." if exc.code == 403 else ""
            raise XApiError(f"X API returned HTTP {exc.code}: {api_error(body)}.{hint}") from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            if attempt == attempts:
                raise XApiError(f"Network request failed after retries: {exc}") from exc
            time.sleep(min(2**attempt + random.random(), 60))
    raise XApiError("Request retry limit reached")


def run_fetch(args: argparse.Namespace, api_key: str) -> int:
    username = args.username.strip().lstrip("@")
    if not username:
        raise RuntimeError("username cannot be empty")
    if args.max_posts is not None and args.max_posts <= 0:
        raise RuntimeError("--max-posts must be greater than zero")

    output = (args.output or Path(f"{username}-posts.jsonl")).expanduser().resolve()
    state_path = output.with_suffix(output.suffix + ".state.json")
    output.parent.mkdir(parents=True, exist_ok=True)
    if args.restart:
        output.unlink(missing_ok=True)
        state_path.unlink(missing_ok=True)

    query = query_for(args, username)
    request_signature = signature(query, args.start_time, args.end_time)
    state = read_state(state_path)
    if state and state.get("signature") != request_signature:
        raise RuntimeError("checkpoint settings differ; use another --output or pass --restart")
    if state and state.get("complete"):
        print(f"Export is already complete: {output}")
        return 0

    seen = read_posts(output)
    until_id = state.get("until_id") if state else None
    empty_streak = int(state.get("empty_streak", 0)) if state else 0
    pages = int(state.get("pages", 0)) if state else 0
    total = len(seen)

    print(f"Account:  @{username}")
    print(f"Output:   {output}")
    print(f"Resuming: {total:,} posts" if total else "Starting new export")
    if args.max_posts and total >= args.max_posts:
        print(f"Already reached --max-posts={args.max_posts:,}.")
        return 0

    while True:
        requested_cursor = until_id
        page_size = 500 if not args.max_posts else max(10, min(500, args.max_posts - total))
        params = {"query": query, "max_results": str(page_size), "tweet.fields": POST_FIELDS}
        # X rejects until_id combined with timestamps. The first page anchors the
        # requested time range; subsequent ID-cursor pages enforce start-time below.
        if until_id:
            params["until_id"] = until_id
        else:
            params["start_time"] = args.start_time
            if args.end_time:
                params["end_time"] = args.end_time

        payload, headers = fetch_page(api_key, params)
        posts = payload.get("data", [])
        if not posts and payload.get("errors"):
            raise XApiError(json.dumps(payload["errors"], ensure_ascii=False))
        added = 0
        stopped_mid_page = False
        passed_start = False
        start_bound = args.start_time[:19]
        with output.open("a", encoding="utf-8") as stream:
            for index, post in enumerate(posts):
                if str(post.get("created_at", ""))[:19] < start_bound:
                    passed_start = True
                    continue
                post_id = str(post["id"])
                if post_id in seen:
                    continue
                stream.write(json.dumps(post, ensure_ascii=False, separators=(",", ":")) + "\n")
                stream.flush()
                seen.add(post_id)
                total += 1
                added += 1
                if args.max_posts and total >= args.max_posts:
                    stopped_mid_page = index < len(posts) - 1
                    break

        pages += 1
        if stopped_mid_page:
            until_id = requested_cursor
            complete = False
        elif passed_start:
            complete = True
        elif posts:
            empty_streak = 0
            until_id = min((str(post["id"]) for post in posts), key=int)
            complete = False
        else:
            empty_streak += 1
            complete = empty_streak >= EMPTY_PAGES_BEFORE_COMPLETE

        write_state(
            state_path,
            {
                "complete": complete,
                "empty_streak": empty_streak,
                "pages": pages,
                "posts_written": total,
                "query": query,
                "signature": request_signature,
                "until_id": until_id,
            },
        )
        remaining = headers.get("x-rate-limit-remaining", "?")
        print(f"Page {pages:,}: received {len(posts):,}, added {added:,}; total {total:,}; remaining {remaining}")
        if args.max_posts and total >= args.max_posts:
            print("Stopped at --max-posts. Run without it to continue.")
            return 0
        if complete:
            print(f"Done. Saved {total:,} posts to {output}")
            return 0
        if not posts:
            print(f"Empty page {empty_streak}/{EMPTY_PAGES_BEFORE_COMPLETE}; retrying.", file=sys.stderr)
            time.sleep(2 * empty_streak)
        else:
            time.sleep(3.5)


def main(argv: list[str] | None = None) -> int:
    try:
        args = parser().parse_args(argv)
        load_dotenv()
        api_key = os.environ.get("X_API_KEY")
        if not api_key:
            raise RuntimeError("X_API_KEY is required; export it or add it to .env")
        if args.command == "fetch":
            return run_fetch(args, api_key)
        raise RuntimeError(f"unknown command: {args.command}")
    except KeyboardInterrupt:
        print("\nStopped. Run the same command to resume.", file=sys.stderr)
        return 130
    except (XApiError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
