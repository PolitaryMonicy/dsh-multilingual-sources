from __future__ import annotations

import argparse
import importlib.util
import io
import json
import re
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "dsh_multilingual_sources.py"


def load_cli():
    spec = importlib.util.spec_from_file_location("dsh_multilingual_sources", CLI)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


cli = load_cli()


class ParserTests(unittest.TestCase):
    def test_all_sources_are_registered(self):
        parser = cli.build_parser()
        action = next(
            a for a in parser._actions if isinstance(a, argparse._SubParsersAction)
        )
        self.assertEqual(
            set(action.choices),
            {
                "iranica",
                "iranica-index",
                "iranica-search",
                "wiki",
                "wikidata",
                "grokipedia",
                "pleiades",
                "wayback",
                "britannica",
                "doctor",
                "runivers",
                "tol",
                "tol-sitemap",
                "bdrc",
                "bdrc-search",
                "bdrc-templates",
                "bdrc-table",
                "sahapedia",
                "sahapedia-search",
                "nai",
                "nai-search",
                "seadl",
                "sparql",
            },
        )

    def test_wiki_multilingual_options(self):
        args = cli.build_parser().parse_args(
            ["wiki", "Балх", "--lang", "ru", "--full", "--format", "json"]
        )
        self.assertEqual(args.cmd, "wiki")
        self.assertEqual(args.lang, "ru")
        self.assertTrue(args.full)
        self.assertEqual(args.format, "json")
        self.assertIs(args.func, cli.cmd_wiki)

    def test_doctor_does_not_accept_output_format(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            cli.build_parser().parse_args(["doctor", "--format", "json"])


class TextAndProvenanceTests(unittest.TestCase):
    def test_transliteration_folding(self):
        self.assertEqual(cli._fold("Ḡazni"), "ghazni")
        self.assertEqual(cli._fold("Bāḵtar"), "bakhtar")
        self.assertEqual(cli._skel("Khorasan"), "korasan")
        self.assertEqual(cli._match_rank("ghazni", "ghazni"), 0)

    def test_sitemap_locs_unescapes_entities(self):
        xml = (
            "<urlset><url><loc>https://example.org/a&amp;b</loc></url>"
            "<url><loc>https://example.org/c</loc></url></urlset>"
        )
        self.assertEqual(
            cli.sitemap_locs(xml),
            ["https://example.org/a&b", "https://example.org/c"],
        )

    def test_json_output_has_provenance(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "result.json"
            args = argparse.Namespace(format="json", out=str(out))
            with redirect_stderr(io.StringIO()):
                cli._emit(args, "正文", {"source": "demo", "url": "https://example.org"})

            payload = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(payload["text"], "正文")
            meta = payload["meta"]
            self.assertEqual(meta["source"], "demo")
            self.assertEqual(meta["url"], "https://example.org")
            self.assertEqual(meta["tool_version"], cli.__version__)
            self.assertRegex(
                meta["retrieved_at"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$"
            )

    def test_seed_index_is_present(self):
        index = ROOT / "data" / "iranica_slugs.txt"
        lines = index.read_text(encoding="utf-8").splitlines()
        self.assertGreater(len(lines), 1000)
        self.assertTrue(all(line.strip() for line in lines[:100]))


class CommandLineTests(unittest.TestCase):
    def run_cli(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(CLI), *args],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )

    def test_version_uses_new_name(self):
        result = self.run_cli("--version")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("dsh-multilingual-sources", result.stdout)
        self.assertNotIn("dsh_sources", result.stdout)

    def test_help_uses_new_name_and_commands(self):
        result = self.run_cli("--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("dsh-multilingual-sources", result.stdout)
        self.assertIn("wiki", result.stdout)
        self.assertIn("runivers", result.stdout)
        self.assertNotIn("dsh_sources.py", result.stdout)
        self.assertNotIn("史地参考源", result.stdout)


if __name__ == "__main__":
    unittest.main()
