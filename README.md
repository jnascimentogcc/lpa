# LPA · Language Process Automation

LPA automates tasks in web applications using natural language instructions. Provide a starting URL, a goal, and optionally the result you expect to see. The executor observes the page and chooses the next action. An independent validator checks the result. You can watch Chromium in a separate window and answer questions or approve requests in the dashboard.

LPA runs locally on Windows for one user and handles one run at a time. **Model decisions use the OpenAI API**, including in the demo. These calls require internet access and may incur charges.

The dashboard opens in English by default. You can also use [Portuguese (Portugal)](#language). This guide uses the English labels.

[Installation](#installation) · [Language](#language) · [First run](#first-run) · [Dashboard](#using-the-dashboard) · [Saved actions](#saving-actions) · [Rules](#managing-rules) · [API integration](#api-integration) · [Troubleshooting](#troubleshooting)

## Installation

Open PowerShell in the project folder. You need `uv`, Node.js with npm (Node.js 24 recommended), and an OpenAI API key. The commands below use Python 3.13.

### 1. Prepare the environment

Check that the folder contains `package.json`, `pyproject.toml`, `.env.example`, `block_catalog.json`, `english.json`, and `src/english.json`. The server reads the block list and backend translations at startup. The frontend build includes its own translations from `src/english.json`.

```powershell
uv sync --locked --python 3.13
uv run playwright install chromium
npm.cmd ci
npm.cmd run build
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
npm.cmd run setup:api
notepad.exe .env
```

The `setup:api` command adds missing local keys to `.env`. It preserves existing entries, including empty ones. If you already had an `.env` file, check that each key has a value.

### 2. Configure access

In the editor, enter your `OPENAI_API_KEY` and save the file. Locate `LPA_APPROVAL_KEY` for signing in to the dashboard.

| Variable | Purpose |
| --- | --- |
| `OPENAI_API_KEY` | Access to OpenAI for running tasks, validating results, and generating suggestions. |
| `LPA_APPROVAL_KEY` | Dashboard sign-in and human approval decisions through the API. Grants full dashboard access. |
| `LPA_API_KEY` | Lets an integration start tasks by slug, check status, answer questions, and cancel its own runs. |
| `OPENAI_MODEL` | Executor model. Defaults to `gpt-4.1-mini`. Requires support for the Responses API and tool calling. |
| `OPENAI_VALIDATOR_MODEL` and `OPENAI_ASSISTANT_MODEL` | Optional models that support structured outputs. Each defaults to `OPENAI_MODEL`. |
| `LPA_CHANNEL` | Leave commented out to use the Chromium build installed by Playwright. Set to `chrome` to use an existing Chrome installation. |
| `LPA_WEBHOOK_URL` and `LPA_WEBHOOK_SECRET` | Optional destination and separate signing secret for [status webhooks](#status-webhooks). |

The two local access keys must be different and each must contain at least 32 printable ASCII characters. Omit both to try the local dashboard without authentication. Running actions by slug through the API and managing rules require both keys. The server fails to start if you configure only one.

### 3. Start the server and sign in

```powershell
npm.cmd start
```

Keep the terminal open. Open the [dashboard at 127.0.0.1:8765](http://127.0.0.1:8765/), enter the approval key in **Approval key**, and select **Sign in**. Look for **Connected**. The session lasts up to eight hours and ends when the server restarts. Use the exact address shown, including `127.0.0.1`, and keep the service accessible only on your local machine.

Press **Ctrl+C** in the terminal to stop the server. For an existing installation, see [Updating and restarting](#updating-and-restarting).

## Language

Choose **English** or **Português (Portugal)** from the language selector on the sign-in screen or in the navigation menu. The dashboard switches immediately and keeps your draft. LPA saves the preference in the browser’s `lpa_language` cookie for one year. A new browser profile starts in English.

The selected language applies to the local demo and to new AI suggestions, questions and validation explanations. An active run keeps the language it started with. Switching languages leaves saved instructions, criteria, site content and previous AI responses unchanged. If a criterion quotes the demo’s success message, use “Simulated registration successful” in English or “Registo simulado com sucesso” in Portuguese.

The setup and restart commands also default to English. For Portuguese terminal messages, set `$env:LPA_CLI_LANGUAGE = 'pt-PT'` in PowerShell before running `npm.cmd run setup:api` or `npm.cmd run restart`. This setting is independent of the dashboard.

## First run

Start with the local customer form. It simulates registration without creating a real customer. LPA keeps a record of the run.

1. Open **Dashboard** and select **Ad hoc run**. Set **Starting URL** to `http://127.0.0.1:8765/demo`. If a live application is selected, choose **Return to demo**.
2. Paste the following instructions into **What do you want to automate?**.

   > Register Ana Costa from Porto, with email ana@example.org, on the Premium plan. She is a business customer from Atlas and wants to receive updates.

3. In **Completion criterion**, specify the exact success message displayed by the English demo.

   > The page displays “Simulated registration successful”.

4. Select **Run task**. Watch the separate Chromium window. When the agent checks **Business customer**, it should find the additional **Company name** field and enter “Atlas”.
5. Under **Approval**, review the details and select **Approve submission** to allow the simulated registration. Select **Reject** to stop before submission.
6. After approval, look for **Completed** under **Run** and the success message under **Validation**. If you enabled screenshots, open **Validation → Run details → View final screenshot** before starting another task.

To repeat the task with the fields in a different order, change the URL to `http://127.0.0.1:8765/demo?v=2`. To try automatic inference, leave the completion criterion blank.

## Using the dashboard

| Menu | What you can do |
| --- | --- |
| **Dashboard** | Run an ad hoc or saved task, monitor activity, and respond to requests. |
| **Sites** | Add, search, edit, disable, and delete starting URLs. |
| **Actions** | Manage reusable instructions and criteria, ask for suggestions, and copy links. |
| **Rules** | Manage blocks, automatic approvals, and observed network requests. |
| **History** | Open any of the last 50 runs to review events, decisions, and metrics. |

### Working with a live application

1. Select **Ad hoc run** and enter the HTTP or HTTPS URL of an application you are authorized to use. You can also select a saved site and choose **Custom instructions**.
2. Describe the goal, the available data, and where to stop. If you only want to prepare a request, say “Leave the form open for review without submitting it.”
3. If the site requires authentication, check **Sign in manually before the task**. Start the run, sign in directly in Chromium, then select **Hand over control** in the dashboard. The executor waits during manual sign-in, and your manual requests can go through directly. Each run starts with a fresh browser session.
4. Choose whether to enable **Capture the final screen with fields masked**. Text outside the fields may still contain confidential information.
5. Select **Run task**. The agent navigates, clicks, fills in fields, and accepts recognized cookie notices in Portuguese or English. Follow progress under **Activity**. If you see **Waiting for an answer**, enter the missing information and select **Reply**.

The executor can enter only text supplied in the instructions after parameter substitution or in one of your answers. Include the values in the instructions even if you also mention them in the criterion.

### Setting the stopping point

The completion criterion is optional. If you leave it blank, LPA infers one at the start of each run. If you provide one, it determines when the agent should stop.

| Goal | Example criterion |
| --- | --- |
| Open | The quote request form is open, the phone field is empty, and the “Liguem-me grátis” (Call me for free) button is visible. |
| Fill in | The form is open with the supplied phone number, there are no visible validation errors, and the request has not been submitted. |
| Submit | The page confirms receipt of the request. |

The validator selects references to the observed URL, open dialog, fields, buttons, and text. LPA resolves those references and checks the page again before confirming completion. If it cannot verify the evidence, it observes the page again without repeating the action. Review the criterion, explanation, and available evidence under **Validation**.

### Responding to an approval request

A site may try to save data as soon as a field is filled in. Check the destination, method, and available data. The preview may mask or truncate values. The available options depend on the request type.

| Option | Effect |
| --- | --- |
| **Approve once** or **Approve submission** | Authorizes only the operation shown. |
| **Approve and add exception** | Authorizes this operation and saves a rule for future runs of the same action. |
| **Block and continue** | Stops the current network request and lets the agent continue. The site may depend on that request. |
| **Always block and continue** | Lets you choose the path, domain, and scope. Review your selection and choose **Confirm block and continue**. |
| **Reject** or **Stop run** in the approval area | Rejects the operation and ends the run with status **Rejected**. |

To cancel a task yourself, select **Stop run** or **Cancel task** in the configuration area. Cancellation cannot undo earlier submissions. Each question or approval request expires after **10 minutes**. The dashboard shows the deadline.

### Understanding the result

| Status | Meaning and next step |
| --- | --- |
| **Completed** | The validator confirmed the criterion. For important operations, verify the result in the application. |
| **Partially completed** | The validator confirmed part of the goal. Read the explanation to see what remains. |
| **Waiting for an answer** or **Waiting for approval** | The run is paused until someone responds or the request expires. |
| **Canceled** or **Rejected** | Someone canceled the task, the request expired, or someone declined it. Check the last decision. |
| **Error** | Read the last event under **Activity**. If the error occurred after filling in or submitting data, check the site before retrying. |

Elapsed time includes waits for human input. Token counts cover calls that report usage. The goal, detailed criterion, result, evidence, and screenshot stay in memory until the next task or server restart. History retains events, decisions, the source of the criterion, and metrics.

## Saving actions

### Create a reusable example

1. Under **Sites → New site**, enter **Demo**, slug `demo`, and URL `http://127.0.0.1:8765/demo`. Keep the site active and select **Save**.
2. Under **Actions → New action**, select **Demo**. Enter **Register customer** as the name and set the slug to `registar-cliente` to match the API example.
3. In **Instructions**, enter “Register Ana Costa from Porto, with email {{email}}, on the Premium plan. She is an individual customer and does not want updates.”
4. In **Completion criterion**, enter “The page displays the message ‘Simulated registration successful’.” Keep the action active and save it.
5. In **Dashboard**, choose the site and action. Set the `email` parameter to `ana@example.org` and select **Run task**.

**Copy link** uses the saved configuration. Once you create these records, the [direct demo link](http://127.0.0.1:8765/executar/demo/registar-cliente) opens the prefilled dashboard. Enter the parameters and click to start. You can edit the URL, instructions, or criterion for this run alone.

LPA generates editable slugs from names. Site slugs are unique across the catalog. Action slugs are unique within each site. Renaming a record preserves its slug. Changing the slug or moving an action to another site changes the link. The selectors show only active records. Before deleting a site, move or delete its actions.

### Get AI suggestions

Create or edit an action under **Actions**. Select the site, enter a name, and choose **Suggest with AI**. You can leave both text fields blank. The assistant receives the site name, URL, and description, plus the action name, instructions, and criterion. Remove sensitive information before requesting suggestions. Each OpenAI call may incur charges.

If prompted, answer up to three questions using the options or your own words. For personal data, ask the agent to request it during the run. Compare the proposal with **View current text**. Apply either text or both, generate another version with the same answers, or discard the proposal. Select **Save** to save the draft. The assistant works without opening the site or starting a run.

### Reuse an action with different data

Use parameters such as `{{telefone}}` and `{{tipo_imovel}}` in the instructions and criterion. This example uses the **OPERADOR** site (slug `operador`) and the `pedido-de-alarme` action.

**Instructions**

> Open the alarm quote form for a property of type {{tipo_imovel}}, enter {{telefone}} in the phone field, and stop before submitting.

**Completion criterion**

> The alarm quote form for {{tipo_imovel}} is open with {{telefone}} in the phone field and no visible errors.

The dashboard displays parameter fields automatically. In the API, supply them in `parameters`.

- After substitution, instructions may contain up to 3,000 characters and the criterion up to 2,000.
- Names start with an ASCII letter or underscore, followed by ASCII letters, digits, or underscores, up to 64 characters in total.
- Supply up to 64 nonempty, single-line scalar values of up to 1,000 characters each. Pass phone numbers and codes as strings to preserve leading zeros.
- LPA substitutes values once in the instructions and criterion. The URL and stored catalog entry stay as saved.
- Use trusted values that you can share with OpenAI. Keep credentials out of parameters.

**OPERADOR** (`https://operador.pt/`) is an example configuration. For a live application, enter the authorized address in your catalog.

## Managing rules

**Rules** requires an authenticated dashboard session. Blocks take precedence over automatic approvals for runs started from either the dashboard or the API.

### Blocks

1. Under **Blocks**, select **New block** and give it a name. Enter a domain or paste a URL. Check the extracted path. LPA discards query parameters and fragments.
2. To block a single endpoint, keep **Exact** and specify the path. For example, `/events` matches both `/events` and `/events/`. To cover paths below it, use **Prefix** with `/events/`. Leave the path blank to cover the entire domain.
3. Choose whether to include subdomains, select the HTTP method and category, and set the scope to all sites, one site, or one action. Blocks cover HTTP and HTTPS on all ports.
4. Enter an address in the test field and select **Test URL** to preview the match. Check **Active** and select **Save rule**.

LPA imports the system catalog from `block_catalog.json` at startup. You can search, filter, edit, disable, and review rule usage. **Restore default** resets a system rule. You can delete manual rules. Changes apply immediately to subsequent and queued requests.

During a run, **Always block and continue** defaults to the exact path across all sites and methods. If LPA hides the path because it may contain a sensitive identifier, review the scope of the domain block before confirming.

### Automatic approvals

Create an authorization from an observed operation. When a saved action requests approval, select **Approve and add exception**. The rule takes effect on the next run. To review or revoke authorizations, open the action and domain group under **Automatic approvals**. You can manage a single operation or the displayed group.

**An authorization covers any path on the same origin, even when field values change.** For example, POST requests to `https://operador.pt/a` and `https://operador.pt/b` can share an authorization if the action, content type, and field structure match. Choose one-time approval if the same fields could serve different purposes. LPA distinguishes HTTP from HTTPS, different subdomains, and nonstandard ports. The rule uses the request’s actual destination, which may differ from the starting site.

- Each exception stores the origin, operation type, field names, and a signature of the structure. It excludes paths, raw query strings, entered values, request bodies, and tokens. For network requests, the signature includes query parameter names without their values.
- Requests with no body can qualify if the URL contains identifiable fields. For example, a POST with `?cdb=AQIT&asc=G` identifies the fields `asc` and `cdb`. The dashboard explains why an exception is unavailable.
- Fully recognized JSON and URL-encoded forms with bodies up to 32,000 bytes can qualify. Binary or incomplete requests and requests without identifiable fields require one-time approval to proceed. For form interactions, LPA must identify the button and fields. Manual sign-in and clarification requests always require human input.
- Only an authenticated dashboard session can create and manage rules. API keys sent in `X-API-Key` do not grant this permission. With authentication disabled, LPA neither creates nor applies approval exceptions.
- Exceptions are unavailable for ad hoc runs and temporary edits to the URL, instructions, or criterion. Changing parameter values is allowed. Saving changes to the instructions, criterion, associated site, or starting URL removes the affected automatic approvals. Editing only names or slugs preserves them.

### Observed requests

Under **Observed requests**, search the last 30 days by domain or action. Review the decision, frequency, and most recent occurrence. Choose **Create block** or, for an eligible action and signature, **Authorize automatically**. The summary covers the last 24 hours. Select **Refresh data** to see recent changes.

Activity records each automatic approval with its exception ID. The agent continues without entering the waiting-for-approval state. Usage counts measure authorizations applied. Check the outcome under **Validation**.

## API integration

Requests authenticated with `X-API-Key` default to English independently of the dashboard. Send `Accept-Language: pt-PT` when starting a run to request Portuguese (Portugal) from the agents. Include the same header when polling for Portuguese event messages. Use `Accept-Language: en` for English. The language does not change JSON keys, status codes, decision values or slugs.

### Run the demo action

First create the `demo` site and `registar-cliente` action described in [Saving actions](#saving-actions). Keep the dashboard open for approval. In a second PowerShell window, supply the execution key through the `LPA_API_KEY` environment variable. PowerShell does not load `.env` automatically. If the variable is missing, the example prompts for the key and hides it as you type.

```powershell
$base = 'http://127.0.0.1:8765'
if (-not $env:LPA_API_KEY) {
    $key = Read-Host 'LPA_API_KEY' -AsSecureString
    $env:LPA_API_KEY = [System.Net.NetworkCredential]::new('', $key).Password
}
$headers = @{ 'X-API-Key' = $env:LPA_API_KEY }
$body = @{
    parameters = @{ email = 'ana@example.org' }
    capture = $false
} | ConvertTo-Json
$run = Invoke-RestMethod -Method Post -Uri "$base/api/execute/demo/registar-cliente" -Headers $headers -ContentType 'application/json' -Body $body
$runId = $run.run_id
$run
```

The server returns HTTP 202 and a `run_id`. Keep that ID. For an action without parameters, send `{}`. If the connection drops after the POST, check the dashboard before retrying to avoid starting a second run.

Check the status as often as needed. When you see `approval`, review the request in the dashboard, select **Approve once** or **Approve submission**, and check again until the run reaches a final state.

```powershell
$state = Invoke-RestMethod -Uri "$base/api/runs/$runId" -Headers $headers
$state | Select-Object id, status, step, checks, pending
$state.events | Select-Object -Last 5
```

To cancel an active API run, use the following command.

```powershell
Invoke-RestMethod -Method Post -Uri "$base/api/runs/$runId/cancel" -Headers $headers -ContentType 'application/json' -Body '{}'
```

### Answer questions and handle approvals

Send JSON to `POST /api/runs/{id}/reply`. Replace the sample token with `pending.token` from the current status response. Each token is single-use and expires at `pending.expires_at` (Unix time in seconds).

| Situation | Key in `X-API-Key` | Example body |
| --- | --- | --- |
| `question` — provide missing information | `LPA_API_KEY` for a run started by the integration | `{"token":"…","decision":"answer","answer":"Porto"}` |
| `approval` — approve once | `LPA_APPROVAL_KEY` | `{"token":"…","decision":"approve"}` |
| `approval` — reject and stop | `LPA_APPROVAL_KEY` | `{"token":"…","decision":"reject"}` |
| `approval` — block a network request and continue | `LPA_APPROVAL_KEY` | `{"token":"…","decision":"block"}` |

While approval is pending, the integration receives only the deadline in `pending`. To decide outside the dashboard, the approver calls `GET /api/runs/{id}` with the approval key, reviews `pending.action`, `pending.url`, `pending.fields`, `pending.mode`, and the deadline, then sends the human decision. Keys identify roles. If you build your own interface, authenticate the person and keep the approval key separate from the automated executor.

Permanent decisions (`approve_and_remember` and `block_and_remember`) require an authenticated dashboard session. To remember a block, the dashboard sends `extent` (`path`, `domain`, or `subdomains`) and `scope` (`global`, `site`, or `action`). The backend obtains the destination from the pending request.

### Status webhooks

Set `LPA_WEBHOOK_URL` on the server (HTTPS or HTTP on loopback) and choose a separate `LPA_WEBHOOK_SECRET` of at least 32 bytes, distinct from both access keys. Restart the server. The server controls a single destination for all clients. It sends a JSON POST for each transition between `running`, `question`, `approval`, `done`, `partial`, `error`, `cancelled`, and `rejected`. The payload contains only metadata. Slugs may be null for dashboard runs.

```json
{"event_id":"…","event":"run.status","time":"2026-12-16T12:00:00+00:00","run_id":"…","status":"approval","site_slug":"operador","action_slug":"pedido-de-alarme"}
```

Verify `X-LPA-Signature` before parsing the JSON. In Python, calculate the signature using the original request body as bytes.

```python
import hashlib, hmac, os, time

def verify(headers, body):
    ts = headers.get("X-LPA-Timestamp", "")
    if not ts.isascii() or not ts.isdigit() or len(ts) > 12 or abs(time.time() - int(ts)) > 300:
        return False
    secret = os.environ["LPA_WEBHOOK_SECRET"].encode()
    digest = hmac.new(secret, ts.encode() + b"." + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest("sha256=" + digest, headers.get("X-LPA-Signature", ""))
```

Deduplicate by `event_id` and respond with HTTP 2xx. The SQLite queue preserves delivery order and resumes delivery to the same destination after a restart. The server retries failed deliveries after 2 seconds and then 4 seconds. After three failures it logs a warning and discards the notification. It does not follow redirects. Check the current run status before making a decision.

### Local API reference

See [Swagger](http://127.0.0.1:8765/docs) for schemas. POST requests require JSON. Send `{}` for operations without fields. The dashboard sends its local origin and session cookie. Integration clients send `X-API-Key` and can omit the origin header.

| Route | Purpose |
| --- | --- |
| GET /health | Check the version, run status, and sign-in requirement. |
| POST /session | Sign in to the dashboard with `X-Panel-Key` and body `{}`. |
| POST /api/runs | Start a run with `goal` and `url`. Optional fields are `site_id`, `action_id`, `parameters`, `manual` (default false), `criterion` (up to 2,000 characters), and `capture` (default true). |
| POST /api/execute/{site_slug}/{action_slug} | Start a saved action with the integration key and obtain the run ID. |
| GET /api/runs | Get dashboard configuration, the current run, and history. |
| GET, POST /api/sites and /api/actions | List or create entries. Filter actions with `?site_id=1`. |
| POST /api/actions/suggest | Send `site_id`, `name`, and optionally `goal`, `criterion`, `answers` (`question` and `answer` pairs), and `regenerate`. Returns `questions` or a proposed `goal` and `criterion`. |
| GET, PUT, DELETE /api/sites/{id} and /api/actions/{id} | Retrieve, update, or delete an entry. |
| GET /api/catalog/{site_slug}/{action_slug} | Resolve an active site and action. |
| GET, POST /api/block-rules | List or create blocks. |
| GET, PUT, PATCH, DELETE /api/block-rules/{id} | Retrieve, edit, toggle, or delete a manual block. |
| POST /api/block-rules/preview | Test whether a URL matches a rule. |
| POST /api/block-rules/{id}/restore | Restore a system rule. |
| GET /api/observed-requests | Get grouped requests and counters for the last 24 hours. |
| POST /api/observed-requests/{id}/approve | Authorize an eligible observed operation. |
| POST /api/approval-exceptions/batch | Enable, disable, or delete operations in the same group. |
| GET /api/approval-exceptions | List exceptions in an authenticated dashboard session. Optional filters are `site_id`, `action_id`, `active`, and `q`. |
| GET, PATCH, DELETE /api/approval-exceptions/{id} | Retrieve, toggle with `{"active":false}`, or delete an exception in an authenticated dashboard session. |
| GET /api/runs/{id} | Check a run. |
| GET /api/runs/{id}/screenshot | Retrieve the latest run’s JPEG screenshot if available. |
| POST /api/runs/{id}/reply | Send `token` and `decision` for the request type. Include `answer` for clarifications. |
| POST /api/runs/{id}/cancel | Cancel a run with an empty JSON object `{}`. |
| WS /ws | Receive dashboard and history snapshots on connection and on each update. |

The dashboard sends `action_id` in `POST /api/runs` to link the run to a saved action. The server checks the saved instructions, criterion, and URL before substituting parameters. Only an authenticated dashboard session can send `approve_and_remember` with a token for a request containing `pending.exception`. The server derives the rule from the intercepted operation. History confirms that the rule was saved after verification and execution of the click or release of the request.

## Updating and restarting

Finish or cancel the active task. After updating the code or dependencies, run these commands in the project folder.

```powershell
uv sync --locked --python 3.13
uv run playwright install chromium
npm.cmd ci
npm.cmd run build
npm.cmd run restart
```

If you changed only `.env`, restart the server. The restart command uses Python from `.venv`, verifies that the process belongs to this project, and starts the server in the background. Reopen the dashboard and sign in. To confirm startup, check `agentVersion`, `current`, and `loginRequired` on the [server health page](http://127.0.0.1:8765/health).

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| The dashboard fails to open or shows **Connecting…** | Confirm that the server is running at `127.0.0.1:8765`. Check the terminal or, if you used `restart`, see `.cache/server.log`. |
| `FileNotFoundError` when reading `block_catalog.json` | Restore the catalog from the same project version alongside `network_rules.py` before starting the server. |
| **Outdated server** | Rebuild the dashboard with `npm.cmd run build`, restart the server, and refresh the browser with Ctrl+F5. |
| **A task is running** | Open **Dashboard** and respond to the pending request or cancel the task before restarting. |
| `GetExtendedTcpTable failed` during restart | The command could not identify the process using the port. If you started the server in a terminal, finish the task, press Ctrl+C in that terminal, and run `npm.cmd start` once. |
| **Run task** is disabled | Check the connection, URL, instructions, missing parameters, and version reported by the dashboard. |
| Chromium error | Run `uv run playwright install chromium`. If you set `LPA_CHANNEL`, check that the selected browser is installed. |
| OpenAI error | Check `OPENAI_API_KEY`, the model, connectivity, and quota. Restart after editing `.env`. |
| The form looks correct but the dashboard shows **Error** | Under **Validation → Run details**, check the goal, last page, and available screenshot. Compare the criterion with what was visible. If you only asked to fill in the form, check whether the criterion requires submission confirmation. |
| The site stops responding after a block | Expand the blocked requests under **Activity**. Review the rule under **Rules → Blocks**. Narrow the path or disable the rule if it blocks a required operation. |
| API error | `401` means missing or invalid authentication, `403` insufficient permission or invalid origin, `404` missing or inactive resource, `409` conflict, busy run, or expired decision, `422` invalid data, and `503` missing OpenAI key at startup of a run. |

## Privacy and limits

- The agent observes the main window and selects one tool at a time. Each run allows up to 30 decisions and five minutes of active processing. Time spent waiting for human input is excluded. The agent can enter only text supplied in the instructions or in an answer.
- For GET form submissions and links recognized as write operations, LPA requests confirmation before the click. Ordinary searches proceed automatically. For POST, PUT, PATCH, and DELETE, approval applies to the intercepted request, including autosaves. The preview may omit sensitive or lengthy values.
- GraphQL queries and some recognized POST searches proceed automatically. When accepting cookies, LPA allows one recognized same-origin consent request during the click without confirmation. Ambiguous requests may require approval even when a site uses them only to read data. Review each submission before authorizing it.
- GET, HEAD, OPTIONS, browser redirects, local storage, and manual actions may have side effects without another confirmation. The starting URL opens directly. Avoid links that perform an operation as soon as they open.
- Secondary windows, WebSockets on the target site, service workers, files, and interaction inside iframes are unsupported. Sites using external authentication, CAPTCHAs, complex editors, or continuous traffic may fail. Long-running requests can time out while waiting for approval.
- OpenAI receives the instructions, clarifications, actions, portions of visible text, control names, and values. LPA excludes password fields and some other sensitive fields. Filtering can miss secrets. Use only content you can share with the API. Calls use `store=false` and may incur charges.
- Run history stores the site origin and general events. It excludes the result, approved values, and instruction text. The local dashboard supports a single user. Keep it off the public network.

LPA stores sites, actions, rules, observations, and history locally in `lpa.sqlite`. Catalog entries are stored in plain text. Keep credentials and personal information out of reusable instructions. Protect the database and `.env` file.

## Tests

To test the **OPERADOR** quote scenario in Chromium, run `uv run pytest -q -k test_dynamic_proposal`. The test simulates the site locally and checks that the apartment alarm form opens with an empty phone field and a visible contact button, without submitting the form.

For the optional live apartment alarm test, set `LPA_TEST_OPERADOR_URL` to the site’s base URL and run `npm.cmd run test:operador`. The test uses OpenAI and saves a screenshot to `.cache/operador-proposta.png` when it finds the form.

Build the frontend before running the local suite.

```powershell
uv run pytest -q -k "not test_real and not test_operador_live"
uv run ruff check
```

Local tests use simulated decisions and headless Chromium. To run both demo variants and the autosave test against a local HTTP server using the configured model, run `uv run pytest -q -k test_real`. These tests require network access, use fictional data, and consume credits. They are skipped if the API key is missing.

To test the assistant with OpenAI, set `$env:LPA_TEST_ASSISTANT='1'` and run `uv run pytest -q test_assistant.py::test_real_assistant`.
