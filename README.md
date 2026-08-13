# x-twitter-tools

Small command-line tools built on the official X API.

The first command, `fetch`, exports every currently available public post by an
account through X API v2 Full-Archive Search. Output is newline-delimited JSON
(JSONL), and interrupted exports resume automatically.

## Requirements

- Python 3.10+
- An X developer app with paid Full-Archive Search access
- An app Bearer Token

## Install

Clone the repository and install it in an isolated environment:

```bash
git clone https://github.com/kaloca/x-twitter-tools.git
cd x-twitter-tools
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
```

## Configure

Set the app's Bearer Token as `X_API_KEY`:

```bash
export X_API_KEY='your-bearer-token'
```

Or create `.env` in the directory where you run `xtools`:

```dotenv
X_API_KEY=your-bearer-token
```

`.env` is ignored by Git. An exported environment variable takes precedence
over the value in `.env`.

## Fetch an account

```bash
xtools fetch catboosted
```

The leading `@` is optional:

```bash
xtools fetch @catboosted
```

By default, posts are saved to `catboosted-posts.jsonl`. A neighboring
`catboosted-posts.jsonl.state.json` checkpoint allows the same command to
resume safely.

Useful options:

```bash
# Choose an output path
xtools fetch catboosted --output data/catboosted.jsonl

# Test access and spending with ten posts
xtools fetch catboosted --max-posts 10

# Exclude replies and reposts
xtools fetch catboosted --exclude-replies --exclude-reposts

# Discard an existing export and begin again
xtools fetch catboosted --restart
```

Run `xtools fetch --help` for all options.

## Notes

- Deleted, protected, suspended, or region-withheld posts may be unavailable.
- The exporter writes each post immediately and de-duplicates IDs when resuming.
- It works around inconsistent X pagination by walking backward with an
  exclusive post-ID cursor after the initial full-archive request.

## Development

```bash
python -m unittest discover -s tests -v
```
