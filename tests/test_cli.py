import argparse
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from x_twitter_tools import cli


class CliTests(unittest.TestCase):
    def test_parser_accepts_fetch_username(self):
        args = cli.parser().parse_args(["fetch", "@catboosted"])
        self.assertEqual(args.command, "fetch")
        self.assertEqual(args.username, "@catboosted")

    def test_dotenv_does_not_override_exported_value(self):
        with tempfile.TemporaryDirectory() as directory:
            env_file = Path(directory) / ".env"
            env_file.write_text("X_API_KEY=from-file\n", encoding="utf-8")
            with patch.dict(os.environ, {"X_API_KEY": "exported"}, clear=True):
                cli.load_dotenv(env_file)
                self.assertEqual(os.environ["X_API_KEY"], "exported")

    def test_dotenv_loads_quoted_value(self):
        with tempfile.TemporaryDirectory() as directory:
            env_file = Path(directory) / ".env"
            env_file.write_text('X_API_KEY="secret"\n', encoding="utf-8")
            with patch.dict(os.environ, {}, clear=True):
                cli.load_dotenv(env_file)
                self.assertEqual(os.environ["X_API_KEY"], "secret")

    def test_fetch_resumes_with_until_id(self):
        responses = [
            ({"data": [{"id": "90", "created_at": "2024-02-08T00:00:00.000Z", "text": "older"}]}, {}),
            ({}, {}),
            ({}, {}),
            ({}, {}),
        ]
        calls = []

        def fake_fetch(_api_key, params):
            calls.append(dict(params))
            return responses.pop(0)

        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "posts.jsonl"
            output.write_text('{"id":"100","created_at":"2024-02-09T00:00:00.000Z","text":"new"}\n')
            args = argparse.Namespace(
                username="@catboosted",
                output=output,
                start_time=cli.ARCHIVE_START,
                end_time=None,
                exclude_replies=False,
                exclude_reposts=False,
                max_posts=None,
                restart=False,
            )
            with patch.object(cli, "fetch_page", side_effect=fake_fetch), patch.object(cli.time, "sleep"):
                self.assertEqual(cli.run_fetch(args, "secret"), 0)
            rows = [json.loads(line) for line in output.read_text().splitlines()]
            self.assertEqual([row["id"] for row in rows], ["100", "90"])
            self.assertEqual(calls[1]["until_id"], "90")
            self.assertNotIn("start_time", calls[1])


if __name__ == "__main__":
    unittest.main()
