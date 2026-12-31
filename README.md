# LabRunner

An async Python library and CLI for Adventure Lab’s mobile API. The CLI and a future web server can share the same `LabRunner` class. There’s no browser app yet.

## Install and try the offline demo

Use Python 3.11 or newer. From the project directory on macOS or Linux, run the following commands.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
labrunner --demo show
labrunner --demo stage
labrunner --demo show --hashes
labrunner --demo journals
labrunner --demo check
labrunner --demo submit --confirm
```

Enter **lantern** at each answer prompt. The demo supplies a fictional account, two stages, a location reading and a simulated submission response. Each invocation starts fresh. It uses no network, application key or saved session.

Run `labrunner --help` for all commands or `python -m labrunner --help` to invoke the module. Run `python -m unittest discover -v` from the checkout for offline tests.

### Migrating from 0.1

Replace `node dist/cli.js` with `labrunner` in shell commands. Existing environment variables, POSIX session files and JSON field names carry over. The Python library uses snake_case methods and attributes. Use `.wire()` for a JSON-compatible dictionary with the original API casing.

## Connect to Adventure Lab

Supply an authorized application key through `LABRUNNER_CONSUMER_KEY` in the server or CLI environment. The reports omit the key. Use a secret manager or hidden shell prompt. Keep secrets out of command arguments, version control and browser bundles.

The example below uses the adventure and first stage in the compatibility report. Use your own username for `$USER_NAME`.

```sh
A=7619c0f6-6c65-4174-9258-1997e51d3ecf
S=0461968a-7e59-454d-b49f-8293f34a1a43
labrunner --anonymous show "$A"
labrunner login "$USER_NAME"
labrunner me
labrunner show "$A" --json
labrunner stage "$A" "$S"
labrunner show "$A" --hashes
labrunner journals "$A"
```

**Answer hashes** appear under each stage in `show --hashes` and in the individual `stage` view. Plain `show` keeps the compact stage list. For scripts, `show --json` continues to include available hashes in `stageSummaries` with or without the flag.

The single-answer field is `findCodeHashBase16V2`. The multiple-answer field is `answerCodeHashesBase16V2`. LabRunner accepts capitalization variants such as `findCodeHashBase16v2` and uses the field names above in JSON. It preserves hash values, array order, explicit nulls and absent fields. Anonymous details may omit both.

Signed-in details can include account-specific hashes and journal content for unfinished stages. Treat the output as private. The `journals` command selects completed stages with journal content from those details.

If a stage has no usable V2 hashes, `show --hashes` and `stage` report on stderr whether they sent a bearer token. Use the commands below to inspect the exact field names returned by the API without printing values. The first lists fields for one stage, and the second lists all distinct stage fields in the adventure.

```sh
labrunner stage "$A" "$S" --fields
labrunner show "$A" --fields
```

A successful `labrunner me` verifies account access. The adventure response can still omit the fields or supply empty values.

### Inspect HTTP requests and responses

Add `--debug` before or after a command to send the HTTP trace to stderr. Normal output stays on stdout. For example, compare the stage keys in the unprojected response with the values in the CLI output.

```sh
labrunner --debug show "$A" --hashes 2>labrunner-http.log
labrunner stage "$A" "$S" --json --debug
```

The trace includes the method, URL, request headers and body, response status, headers and decoded body, including error responses. It shows original field names before Pydantic validation. HTTPX decompresses content. The trace masks authorization, consumer keys, cookies, passwords, tokens and submitted answer fields. Sensitive JSON bodies may be reformatted during redaction. Non-JSON bodies from login, refresh and submission are suppressed.

**Keep traces private.** They can contain usernames, coordinates, answer hashes, journals and unknown service fields. Use `--fields` alone when you only need names. For library use, pass a callback such as `LabRunner(consumer_key, trace=print)` to receive each redacted message.

### Sessions

- Passwords and answers use a masked terminal prompt or standard input. The CLI saves only tokens and reported expiry information. On POSIX, the file is `$XDG_CONFIG_HOME/labrunner/session.json` or `~/.config/labrunner/session.json`, with mode 0600 in a 0700 directory. Tokens are plaintext on disk.
- For a temporary session, supply `LABRUNNER_ACCESS_TOKEN` without the bearer prefix. It takes precedence over the stored session for API calls. `--anonymous` skips both sources on public reads.
- `refresh` explicitly renews the stored session. It sends the refresh token without a bearer header and saves only credentials returned by the service. Missing replacement refresh tokens require signing in again for the next renewal. Timing, units of `expiresIn` and rotation behavior remain unverified.
- `logout` removes the local file. It leaves shell variables and upstream sessions unchanged.

### Discovery

```sh
labrunner search --lat 37.2764 --lon -6.94095 --radius 1000 --take 25
labrunner nearby "$A" --lat 37.2764 --lon -6.94095 --radius 1000
```

The radius is the final value in metres. Search defaults to 25 results as a CLI choice. Nearby stage search requires a session and excludes the named adventure, owned, completed and unplayable adventures, with `Take` set to 300 as in the report. Both return experimental JSON. Search filters, pagination and result envelopes remain unverified.

### Check or submit one answer

Use an actual current device location reading. Set `$FIX` to a JSON file in the shape of a browser `GeolocationPosition.toJSON()` result. The CLI reads it after the answer prompt. Required fields are `coords.latitude`, `coords.longitude` in degrees, `coords.accuracy` in metres and `timestamp` in Unix milliseconds. The CLI does not collect GPS readings itself.

```sh
labrunner check "$A" "$S" --fix "$FIX"
```

Both commands read the current account and adventure. The library preserves the exact account GUID, normalizes one supplied answer as documented and compares the UTF-8 MD5 digest against the returned hash or hashes. A failed check sends no answer. A match only establishes local agreement.

**The next command can change live account progress.** Run it only when you intend to submit. It checks the answer again, then sends one normalized answer with the challenge type. It never automatically retries. If the connection fails, reload the adventure before deciding whether to retry.

```sh
labrunner submit "$A" "$S" --fix "$FIX" --confirm
labrunner show "$A"
```

LabRunner uses a conservative local policy while unlock and sequencing rules remain unverified. It requires an unfinished, non-final SingleChoice or MultiChoice stage in an unarchived Nonsequential adventure. The fix must be at most 30 seconds old and its accuracy circle must fit inside the geofence. The program trusts the supplied device reading. Sequential, final and Lodestone/NFC gameplay remain unsupported. Location stays local in this flow.

Use `--json` for machine-readable results. Diagnostics go to stderr. A failed local match exits with status 1. Successful submission command execution means a recognized response arrived. Reload to verify completion since the server's result enum is unknown.

## Use the library

Use an async context manager for each caller. HTTPX manages the connections, and Pydantic validates typed responses. A signed-in session is optional when reading public details.

```python
import asyncio
import os

from labrunner import LabRunner


async def main():
    async with LabRunner(
        consumer_key=os.environ["LABRUNNER_CONSUMER_KEY"],
        access_token=os.getenv("LABRUNNER_ACCESS_TOKEN"),
    ) as api:
        adventure = await api.adventure("7619c0f6-6c65-4174-9258-1997e51d3ecf")
        for stage in adventure.stage_summaries:
            print(stage.title, stage.question)
            print(stage.find_code_hash_base16_v2, stage.answer_code_hashes_base16_v2)


asyncio.run(main())
```

| Async methods | Behavior |
| --- | --- |
| `login(username, password)`, `refresh(refresh_token)` | Return a `Session`. Pass `session.access_token` to a new client. Session dumps omit credentials. |
| `me()` | Requires a top-level `publicGuid` and exposes it as `account.public_guid`. |
| `adventure(id)`, `stage(id, stage_id)`, `journals(id)` | Read typed mobile details, one stage or completed journals. |
| `search(latitude=…, longitude=…, radius_in_meters=…, take=25)`, `nearby(exclude_adventure, latitude=…, longitude=…, radius_in_meters=…)` | Return the original decoded JSON. Discovery schemas remain unverified. |
| `check_answer(adventure_guid, stage_guid, answer, position)` | Return a boolean after local validation. Pass a `Position` or device reading dictionary. |
| `submit_answer(adventure_guid, stage_guid, answer, position)` | Repeat the check and send one matching answer. Return a `Submission`. |

Failures raise `LabError` with a `code` and optional HTTP `status`. Requests use a default HTTPX timeout of 15 seconds and reject redirects. Supply `timeout` in seconds or inject an `httpx.MockTransport` via `transport` when constructing a client. Async callers can cancel tasks normally.

## Adding a web UI

1. Instantiate `LabRunner` per request inside a same-origin server adapter. Keep consumer keys and user tokens on the server. Associate credentials with a secure HTTP-only session cookie and protect writes against CSRF.
2. Use the shared models to shape responses for each signed-in user. Avoid shared caches of authenticated details. Treat descriptions and journal text as untrusted content. Validate unknown discovery or submission fields before rendering.
3. Pass current browser geolocation to `check_answer` and reserve `submit_answer` for an explicit user action. Reload details to update progress.

The library does not depend on CLI files, process environment or global session state. `labrunner/client.py` owns upstream requests, `labrunner/models.py` defines the typed data, and `labrunner/gameplay.py` handles local checks. The original backend owns all live state.

## Evidence and limits

Based on the supplied *Adventure Lab Compatibility Assessment* and *Adventure Lab Mobile API Reference* for Android 1.73.0, build 5214. This is an unofficial integration. The reports describe successful public detail reads and user-confirmed login and authenticated details. The included tests use synthetic responses. Before relying on live behavior, verify account and refresh envelopes, discovery results, progression rules and submission outcomes with an authorized account. Direct cross-origin browser support is unconfirmed.
