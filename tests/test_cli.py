import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import httpx

from labrunner import LabRunner, cli

USER = "C0000000-0000-4000-8000-000000000003"


class CliTests(unittest.TestCase):
    def invoke(self, command, stdin=""):
        out, err = io.StringIO(), io.StringIO()
        with patch("sys.stdin", io.StringIO(stdin)), redirect_stdout(out), redirect_stderr(err):
            code = cli.main(command.split())
        self.assertNotRegex(
            out.getvalue() + err.getvalue(), r"fake-(key|pass|access|refresh|renewed)"
        )
        return code, out.getvalue(), err.getvalue()

    def test_module_entry_point(self):
        result = subprocess.run(
            [sys.executable, "-m", "labrunner", "--demo", "show", "--hashes", "--json"],
            capture_output=True,
            text=True,
            timeout=15,
            check=True,
        )
        self.assertIn("Offline demo", result.stderr)
        single, multiple = json.loads(result.stdout)["stageSummaries"]
        self.assertRegex(single["findCodeHashBase16V2"], r"^[a-f0-9]{32}$")
        self.assertNotIn("findCodeHashBase16V2", multiple)
        self.assertEqual(len(multiple["answerCodeHashesBase16V2"]), 2)

    def test_show_hashes_adds_inline_values_in_one_request(self):
        _, plain, _ = self.invoke("--demo show")
        code, annotated, trace = self.invoke("--demo show --hashes --debug")
        self.assertEqual(code, 0)
        self.assertEqual(trace.count("> GET "), 1)
        self.assertNotIn("Base16V2", plain)
        self.assertEqual(
            [line for line in annotated.splitlines() if "Base16V2" not in line],
            plain.splitlines(),
        )
        self.assertRegex(annotated, r"The footbridge .*\n    findCodeHashBase16V2: [a-f0-9]{32}")
        self.assertRegex(annotated, r"The ferry landing .*\n    answerCodeHashesBase16V2: \[")
        self.assertEqual(
            self.invoke("--demo show --json")[1], self.invoke("--demo show --hashes --json")[1]
        )

    def test_hashes_command_is_removed(self):
        with self.assertRaises(SystemExit) as error:
            self.invoke("--demo hashes")
        self.assertEqual(error.exception.code, 2)

    def test_demo_views_and_flag_order(self):
        self.assertIn("answerCodeHashesBase16V2", self.invoke("stage --demo")[1])
        self.assertEqual(len(json.loads(self.invoke("--json show --demo")[1])["stageSummaries"]), 2)
        self.assertEqual(len(json.loads(self.invoke("--demo --json journals")[1])), 1)
        self.assertEqual(json.loads(self.invoke("--demo me --json")[1]), {"publicGuid": USER})

    def test_signed_in_hash_fields_reach_both_commands(self):
        adventure_id = "a0000000-0000-4000-8000-000000000001"
        other = "b0000000-0000-4000-8000-000000000002"
        stages = [
            {"id": USER, "findCodeHashBase16v2": "aBcd", "privateNote": "omit-me"},
            {"id": other, "AnswerCodeHashesBase16v2": ["second", "first"]},
        ]

        def handler(request):
            self.assertEqual(request.headers["Authorization"], "Bearer fake-access")
            self.assertTrue(request.url.path.endswith("/public/adventures/" + adventure_id))
            return httpx.Response(
                200,
                json={
                    "adventureGuid": adventure_id,
                    "title": "Walk",
                    "stageSummaries": stages,
                },
            )

        def client(key, token, **options):
            return LabRunner(key, token, transport=httpx.MockTransport(handler), **options)

        env = {"LABRUNNER_CONSUMER_KEY": "fake-key", "LABRUNNER_ACCESS_TOKEN": "fake-access"}
        with patch.object(cli, "LabRunner", client), patch.dict(os.environ, env, clear=True):
            code, out, err = self.invoke(f"show {adventure_id} --hashes --json")
            self.assertEqual((code, err), (0, ""))
            self.assertEqual(
                json.loads(out)["stageSummaries"],
                [
                    {"id": USER, "findCodeHashBase16V2": "aBcd"},
                    {"id": other, "answerCodeHashesBase16V2": ["second", "first"]},
                ],
            )
            self.assertIn(
                "findCodeHashBase16V2: aBcd", self.invoke(f"stage {adventure_id} {USER}")[1]
            )
            multi = self.invoke(f"stage {adventure_id} {other} --json")
            self.assertEqual(json.loads(multi[1])["answerCodeHashesBase16V2"], ["second", "first"])
            keys = self.invoke(f"stage {adventure_id} {USER} --fields")
            self.assertEqual(json.loads(keys[1]), sorted(stages[0]))
            keys = self.invoke(f"show {adventure_id} --fields")
            self.assertEqual(json.loads(keys[1]), sorted(set(stages[0]) | set(stages[1])))

    def test_debug_shows_unprojected_response_only_on_stderr(self):
        raw = f'{{"id":"{USER}", "findCodeHashBase16v2":"AA", "unknownField": 123}}'

        def client(key, token, **options):
            def handler(request):
                return httpx.Response(
                    200,
                    text=(f'{{"adventureGuid":"{USER}","title":"Walk","stageSummaries":[{raw}]}}'),
                    headers={"Set-Cookie": "fake-renewed", "X-Example": "visible"},
                )

            return LabRunner(key, token, transport=httpx.MockTransport(handler), **options)

        env = {"LABRUNNER_CONSUMER_KEY": "fake-key", "LABRUNNER_ACCESS_TOKEN": "fake-access"}
        with patch.object(cli, "LabRunner", client), patch.dict(os.environ, env, clear=True):
            for args in (
                f"--debug show {USER} --hashes --json",
                f"stage {USER} {USER} --json --debug",
            ):
                code, out, err = self.invoke(args)
                self.assertEqual(code, 0)
                self.assertEqual(
                    json.loads(out), json.loads(self.invoke(args.replace("--debug", "").strip())[1])
                )
                self.assertNotIn("unknownField", out)
                self.assertIn("findCodeHashBase16V2", out)
                self.assertIn(
                    "> GET https://api.groundspeak.com/adventuresmobile/v1/public/adventures/"
                    + USER,
                    err,
                )
                self.assertIn("Authorization: Bearer [redacted]", err)
                self.assertIn("X-Consumer-Key: [redacted]", err)
                self.assertIn("< HTTP/1.1 200 OK", err)
                self.assertIn("X-Example: visible", err)
                self.assertIn(raw, err)

    def test_debug_traces_every_exchange_without_sending_extra_requests(self):
        code, out, err = self.invoke("--demo submit --confirm --debug --json", "light")
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out)["adventureComplete"])
        self.assertEqual(err.count("> GET "), 2)
        self.assertEqual(err.count("> POST "), 1)
        self.assertEqual(err.count("< HTTP/1.1 200"), 3)
        self.assertIn('"Answer": "[redacted]"', err)
        self.assertNotIn('"light"', err)
        self.assertIn("answerCodeHashesBase16V2", err)

    def test_missing_hashes_explain_token_use_on_stderr(self):
        def client(key, token, **options):
            def handler(request):
                stage = {"id": USER}
                if "Authorization" in request.headers:
                    stage.update(findCodeHashBase16v2=None, answerCodeHashesBase16v2=[])
                return httpx.Response(
                    200,
                    json={
                        "adventureGuid": USER,
                        "title": "Walk",
                        "stageSummaries": [stage],
                    },
                )

            return LabRunner(key, token, transport=httpx.MockTransport(handler), **options)

        env = {"LABRUNNER_CONSUMER_KEY": "fake-key", "LABRUNNER_ACCESS_TOKEN": "fake-access"}
        with patch.object(cli, "LabRunner", client), patch.dict(os.environ, env, clear=True):
            code, out, err = self.invoke(f"show {USER} --hashes --anonymous --json")
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(out)["stageSummaries"], [{"id": USER}])
            self.assertIn("Anonymous request", err)
            self.assertIn(
                "No answer hashes available", self.invoke(f"show --hashes {USER} --anonymous")[1]
            )
            self.assertEqual(self.invoke(f"show {USER} --anonymous")[2], "")
            code, out, err = self.invoke(f"stage {USER} {USER} --json")
            self.assertEqual(code, 0)
            self.assertEqual(
                json.loads(out),
                {"id": USER, "findCodeHashBase16V2": None, "answerCodeHashesBase16V2": []},
            )
            self.assertIn("bearer token was sent", err)
            self.assertIn("--fields", err)

    def test_checks_and_explicit_confirmation(self):
        self.assertEqual(self.invoke("--demo check", "wrong")[0], 1)
        self.assertEqual(self.invoke("--demo check", "lantern")[0], 0)
        self.assertEqual(self.invoke("--demo submit", "lantern")[0], 2)
        code, output, err = self.invoke("--demo submit --confirm --json", "L a n t e r n\n")
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(output)["adventureComplete"])
        self.assertNotIn("L a n t e r n", output + err)
        self.assertEqual(self.invoke("submit --confirm", "lantern")[0], 2)

    @unittest.skipUnless(os.name == "posix", "POSIX permissions required")
    def test_private_login_refresh_logout_and_previous_session(self):
        def handler(request):
            self.assertEqual(request.headers["X-Consumer-Key"], "fake-key")
            post = json.loads(request.content or b"{}")
            if request.url.path.endswith("/login"):
                self.assertEqual(post["Password"], "fake-pass")
                return httpx.Response(
                    200,
                    json={
                        "accessToken": "fake-access",
                        "refreshToken": "fake-refresh",
                        "expiresIn": 77,
                    },
                )
            if request.url.path.endswith("/me"):
                self.assertEqual(request.headers["Authorization"], "Bearer fake-access")
                return httpx.Response(200, json={"publicGuid": USER})
            if request.url.path.endswith("/refreshaccesstoken"):
                self.assertEqual(post["RefreshToken"], "fake-refresh")
                return httpx.Response(200, json={"accessToken": "fake-renewed"})
            if request.url.path.endswith("/search"):
                self.assertNotIn("Authorization", request.headers)
                return httpx.Response(200, json=[{"title": "Test", "accessToken": "fake-access"}])
            self.fail("Unexpected HTTP request")

        def client(key, token, **options):
            return LabRunner(key, token, transport=httpx.MockTransport(handler), **options)

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(cli, "LabRunner", client),
            patch.dict(
                os.environ,
                {"XDG_CONFIG_HOME": tmp, "LABRUNNER_CONSUMER_KEY": "fake-key"},
                clear=True,
            ),
        ):
            path = Path(tmp) / "labrunner" / "session.json"
            self.assertEqual(self.invoke("login person --json", "fake-pass\n")[0], 0)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(path.parent.stat().st_mode & 0o777, 0o700)
            self.assertNotRegex(path.read_text(), r"fake-(pass|key)")
            self.assertEqual(
                json.loads(path.read_text()),
                {"accessToken": "fake-access", "refreshToken": "fake-refresh", "expiresIn": 77},
            )
            # Compact JSON written by the previous CLI.
            path.write_text(
                '{"accessToken":"fake-access","refreshToken":"fake-refresh","expiresIn":77}'
            )
            self.assertEqual(self.invoke("me")[1].strip(), USER)
            search = self.invoke("search --anonymous --lat 20 --lon -40 --radius 30")
            self.assertEqual(json.loads(search[1]), [{"title": "Test"}])
            self.assertEqual(self.invoke("refresh")[0], 0)
            self.assertEqual(json.loads(path.read_text()), {"accessToken": "fake-renewed"})
            path.chmod(0o644)
            self.assertIn("private", self.invoke("me")[2])
            self.assertEqual(self.invoke("--demo logout")[0], 2)
            self.assertTrue(path.exists())
            self.assertEqual(self.invoke("logout")[0], 0)
            self.assertFalse(path.exists())
