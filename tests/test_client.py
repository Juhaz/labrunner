import json
import time
import unittest

import httpx

from labrunner import LabError, LabRunner, Point, distance_in_meters, normalize_answer

BASE = "https://api.groundspeak.com/adventuresmobile/v1"
A = "7619c0f6-6c65-4174-9258-1997e51d3ecf"
S = "0461968a-7e59-454d-b49f-8293f34a1a43"
USER = "ABcdeF00-1111-2222-3333-444444444444"
LOCATION = {"latitude": 37.2764166666667, "longitude": -6.94095}
DIGEST = "07bce3c37205449bd7703ef736d53840"
STAGE = {
    "id": S,
    "title": "Plaque",
    "location": LOCATION,
    "isComplete": False,
    "isFinal": False,
    "challengeType": "SingleChoice",
    "geofencingRadius": 20,
    "findCodeHashBase16V2": DIGEST,
}
DETAIL = {
    "adventureGuid": A,
    "title": "Walk",
    "stageSummaries": [STAGE],
    "isArchived": False,
    "adventureType": "Nonsequential",
}
ANSWER = "PÄ ÄΣ– 12"


def fix():
    return {"coords": {**LOCATION, "accuracy": 3}, "timestamp": time.time() * 1000}


class ClientTests(unittest.IsolatedAsyncioTestCase):
    def client(self, *replies, token="plain.token==", trace=None):
        self.calls = []
        queue = iter(replies)

        def respond(request):
            self.calls.append(request)
            try:
                reply = next(queue)
            except StopIteration:
                self.fail("Unexpected HTTP request")
            if isinstance(reply, Exception):
                raise reply
            if isinstance(reply, httpx.Response):
                return reply
            return httpx.Response(200, json=reply)

        return LabRunner("app-key", token, transport=httpx.MockTransport(respond), trace=trace)

    async def test_credentials_and_headers(self):
        session = {"accessToken": "abc", "refreshToken": "r1", "expiresIn": 132}
        login = httpx.Response(200, json=session, headers={"set-cookie": "user=private; Path=/"})
        async with self.client(login, {"accessToken": "new"}, {"publicGuid": USER}) as api:
            signed = await api.login("Me", " pAss ")
            self.assertEqual(signed.for_storage(), session)
            self.assertEqual(signed.wire(), {"expiresIn": 132})
            self.assertNotIn("abc", repr(signed))
            self.assertEqual((await api.refresh("r1")).for_storage(), {"accessToken": "new"})
            self.assertEqual((await api.me()).public_guid, USER)
        self.assertEqual(
            [
                (
                    r.method,
                    str(r.url),
                    json.loads(r.content) if r.content else None,
                    r.headers.get("Authorization"),
                )
                for r in self.calls
            ],
            [
                (
                    "POST",
                    BASE + "/public/accounts/login",
                    {"Username": "Me", "Password": " pAss "},
                    None,
                ),
                (
                    "POST",
                    BASE + "/public/accounts/refreshaccesstoken",
                    {"RefreshToken": "r1"},
                    None,
                ),
                ("GET", BASE + "/public/accounts/me", None, "Bearer plain.token=="),
            ],
        )
        for req in self.calls:
            self.assertEqual(req.headers["X-Consumer-Key"], "app-key")
            self.assertEqual(req.headers["Accept"], "application/json")
            self.assertEqual(req.headers["Content-Type"], "application/json")
            self.assertNotIn("Cookie", req.headers)

    async def test_debug_redacts_login_and_refresh_without_mutating_data(self):
        trace = []
        session = {
            "accessToken": "new-access",
            "refreshToken": "new-refresh",
            "expiresIn": 123,
            "extra": [{"access_token": "nested-secret"}],
        }
        async with self.client(
            session, {"accessToken": "rotated-value"}, trace=trace.append
        ) as api:
            signed = await api.login("person", "password-value")
            refreshed = await api.refresh(signed.refresh_token)
            self.assertEqual(refreshed.access_token, "rotated-value")
        self.assertEqual(json.loads(self.calls[0].content)["Password"], "password-value")
        self.assertEqual(json.loads(self.calls[1].content)["RefreshToken"], "new-refresh")
        self.assertEqual(len(trace), 4)
        self.assertIn('"Password": "[redacted]"', trace[0])
        self.assertIn('"expiresIn": 123', trace[1])
        self.assertIn('"RefreshToken": "[redacted]"', trace[2])
        for secret in (
            "app-key",
            "password-value",
            "new-access",
            "new-refresh",
            "rotated-value",
            "nested-secret",
        ):
            self.assertNotIn(secret, "".join(trace))

    async def test_debug_precedes_http_and_json_errors(self):
        for status in (200, 429):
            trace = []
            text = (
                "unexpected upstream body"
                if status == 200
                else "rate limited plain.token== app-key"
            )
            async with self.client(httpx.Response(status, text=text), trace=trace.append) as api:
                with self.assertRaises(LabError):
                    await api.me()
            self.assertEqual(len(trace), 2)
            self.assertIn(f"HTTP/1.1 {status}", trace[1])
            self.assertIn(text.split()[0], trace[1])
            self.assertNotRegex(trace[1], "plain.token|app-key")
        trace = []
        async with self.client(httpx.ReadTimeout("private"), trace=trace.append) as api:
            with self.assertRaises(LabError):
                await api.me()
        self.assertEqual(len(trace), 1)
        self.assertIn("> GET", trace[0])

    async def test_anonymous(self):
        item = {"id": S, "question": "Which date?"}
        async with self.client({**DETAIL, "stageSummaries": [item]}, token=None) as api:
            self.assertEqual((await api.stage(A, S.upper())).wire(), item)
            with self.assertRaises(LabError) as err:
                await api.me()
            self.assertEqual(err.exception.code, "auth")
        self.assertEqual(len(self.calls), 1)
        self.assertNotIn("Authorization", self.calls[0].headers)
        self.assertEqual(str(self.calls[0].url), BASE + "/public/adventures/" + A)

    async def test_v2_aliases_are_used_by_local_checks(self):
        single = STAGE.copy()
        single["FindCodeHashBase16v2"] = single.pop("findCodeHashBase16V2")
        multi = {**single, "challengeType": "MultiChoice", "answerCodeHashesBase16v2": [DIGEST]}
        for stage in (single, multi):
            async with self.client(
                {"publicGuid": USER}, {**DETAIL, "stageSummaries": [stage]}
            ) as api:
                self.assertTrue(await api.check_answer(A, S, ANSWER, fix()))
                self.assertTrue(all(r.method == "GET" for r in self.calls))

    async def test_hash_version_and_canonical_value_are_preserved(self):
        stage = {
            "id": S,
            "findCodeHashBase16v2": "alternate",
            "findCodeHashBase16V2": "original",
            "answerCodeHashesBase16": ["other-version"],
        }
        async with self.client({**DETAIL, "stageSummaries": [stage]}) as api:
            parsed = await api.stage(A, S)
            self.assertEqual(parsed.wire(), {"id": S, "findCodeHashBase16V2": "original"})
            self.assertEqual(set(parsed.source_fields), set(stage))

    async def test_hashes_journals_and_optional_fields(self):
        done = {
            **STAGE,
            "id": USER,
            "isComplete": True,
            "findCodeHashBase16V2": None,
            "answerCodeHashesBase16V2": ["aA", "bB"],
            "journalMessage": "Done",
            "journalVideoYouTubeId": "id",
        }
        data = {**DETAIL, "stageSummaries": [done, {**STAGE, "journalMessage": "Hidden"}]}
        async with self.client(data, data) as api:
            self.assertEqual((await api.adventure(A)).wire(), data)
            self.assertEqual(
                [j.wire() for j in await api.journals(A)],
                [
                    {
                        "id": USER,
                        "title": "Plaque",
                        "journalMessage": "Done",
                        "journalVideoYouTubeId": "id",
                    }
                ],
            )
        self.assertTrue(
            all(r.headers["Authorization"] == "Bearer plain.token==" for r in self.calls)
        )

    async def test_search_contracts(self):
        raw = {"data": [{"title": "unchanged"}]}
        area = {**LOCATION, "radius_in_meters": 750}
        async with self.client(raw, []) as api:
            self.assertEqual(await api.search(**area, take=19), raw)
            self.assertEqual(await api.nearby(A, **area), [])
        origin = {"Latitude": LOCATION["latitude"], "Longitude": LOCATION["longitude"]}
        self.assertEqual(
            [(r.method, str(r.url), json.loads(r.content)) for r in self.calls],
            [
                (
                    "POST",
                    BASE + "/public/adventures/search",
                    {"Origin": origin, "RadiusInMeters": 750, "Take": 19},
                ),
                (
                    "POST",
                    BASE + "/stages/search",
                    {
                        "Origin": {**origin, "Altitude": 0},
                        "RadiusInMeters": 750,
                        "Take": 300,
                        "ExcludedAdventures": [A],
                        "ExcludeOwned": True,
                        "ExcludeCompleted": True,
                        "ExcludeUnplayable": True,
                        "AdventureTypes": [],
                    },
                ),
            ],
        )

    async def test_invalid_inputs_never_reach_network(self):
        async with self.client() as api:
            for action in [
                api.adventure("../me"),
                api.stage(A, "bad"),
                api.search(latitude=91, longitude=1, radius_in_meters=1),
                api.search(**LOCATION, radius_in_meters=float("nan")),
                api.nearby(A, **LOCATION, radius_in_meters=-1),
                api.submit_answer(A, S, ANSWER, None),
            ]:
                with self.assertRaises(LabError) as err:
                    await action
                self.assertEqual(err.exception.code, "input")
        self.assertEqual(self.calls, [])

    async def test_errors_are_sanitized_and_redirects_blocked(self):
        for reply, code, status in [
            (httpx.Response(401), "http", 401),
            (httpx.Response(429, text="secret phrase"), "http", 429),
            (httpx.Response(302, headers={"Location": "https://example.com"}), "http", 302),
            (httpx.Response(200, text="secret phrase"), "response", None),
            ({"data": {"publicGuid": USER}}, "response", None),
            (httpx.ConnectError("secret phrase"), "network", None),
            (httpx.ReadTimeout("secret phrase"), "network", None),
        ]:
            async with self.client(reply) as api:
                with self.assertRaises(LabError) as err:
                    await api.me()
                self.assertEqual((err.exception.code, err.exception.status), (code, status))
                self.assertNotRegex(str(err.exception), "secret|app-key|plain.token")
                self.assertEqual(len(self.calls), 1)

    async def test_incompatible_response_models(self):
        async with self.client(
            {"Id": A}, {**DETAIL, "adventureGuid": S}, {"accessToken": "abc"}
        ) as api:
            for action in [api.adventure(A), api.adventure(A), api.login("me", "pwd")]:
                with self.assertRaises(LabError) as err:
                    await action
                self.assertEqual(err.exception.code, "response")

    def test_javascript_normalization(self):
        self.assertEqual(normalize_answer(" ‘A’\n“B”\u00a0C\t—–ΟΣ "), "'a'\"b\"c--οσ")
        self.assertNotEqual(normalize_answer("e\u0301"), normalize_answer("É"))
        self.assertEqual(normalize_answer("\ufeffX\u0085"), "x\u0085")

    async def test_local_checks_preserve_guid_case(self):
        async with self.client(
            {"publicGuid": USER}, DETAIL, {"publicGuid": USER.lower()}, DETAIL
        ) as api:
            self.assertTrue(await api.check_answer(A, S, ANSWER, fix()))
            self.assertFalse(await api.check_answer(A, S, ANSWER, fix()))
        self.assertTrue(all(r.method == "GET" for r in self.calls))

    async def test_single_and_multiple_submissions(self):
        for item in [
            STAGE,
            {
                **STAGE,
                "challengeType": "MultiChoice",
                "findCodeHashBase16V2": None,
                "answerCodeHashesBase16V2": ["other", DIGEST],
            },
        ]:
            response = {
                "result": 9,
                "adventureComplete": True,
                "completedAdventureProperties": {"unexpected": 1},
                "journalMessage": "Done",
            }
            async with self.client(
                {"publicGuid": USER}, {**DETAIL, "stageSummaries": [item]}, response
            ) as api:
                self.assertEqual((await api.submit_answer(A, S, ANSWER, fix())).wire(), response)
            self.assertEqual(len(self.calls), 3)
            last = self.calls[-1]
            self.assertEqual((last.method, str(last.url)), ("POST", BASE + "/submitAnswer"))
            self.assertEqual(last.headers["Authorization"], "Bearer plain.token==")
            self.assertEqual(
                json.loads(last.content),
                {
                    "AdventureGuid": A,
                    "StageGuid": S,
                    "ChallengeType": item["challengeType"],
                    "Answer": "pääσ-12",
                },
            )

    async def test_unsupported_incorrect_or_stale_never_write(self):
        for answer, fields, overrides, position, code in [
            ("wrong", {}, {}, fix(), "incorrect"),
            (ANSWER, {"challengeType": "Lodestone"}, {}, fix(), "unsupported"),
            (ANSWER, {"isComplete": True}, {}, fix(), "unsupported"),
            (ANSWER, {"isFinal": True}, {}, fix(), "unsupported"),
            (ANSWER, {}, {"adventureType": "unknown"}, fix(), "unsupported"),
            (ANSWER, {"findCodeHashBase16V2": None}, {}, fix(), "response"),
            (ANSWER, {"location": {**LOCATION, "longitude": 10}}, {}, fix(), "location"),
            (ANSWER, {"geofencingRadius": 2}, {}, fix(), "location"),
            (ANSWER, {}, {}, {**fix(), "timestamp": time.time() * 1000 - 40000}, "location"),
        ]:
            data = {**DETAIL, **overrides, "stageSummaries": [{**STAGE, **fields}]}
            async with self.client({"publicGuid": USER}, data) as api:
                with self.assertRaises(LabError) as err:
                    await api.submit_answer(A, S, answer, position)
                self.assertEqual(err.exception.code, code)
                self.assertTrue(all(r.method == "GET" for r in self.calls))
        self.assertAlmostEqual(
            distance_in_meters(Point(latitude=0, longitude=0), Point(latitude=1, longitude=0)),
            111195,
            delta=1,
        )

    async def test_ambiguous_submission_never_retries(self):
        for reply in [httpx.ReadTimeout("lost"), {"unknown": True}]:
            async with self.client({"publicGuid": USER}, DETAIL, reply) as api:
                with self.assertRaises(LabError):
                    await api.submit_answer(A, S, ANSWER, fix())
                self.assertEqual(len(self.calls), 3)
