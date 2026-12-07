# Payer voice agent

A voice AI agent that phones a health insurer, gets through the IVR, waits on
hold, and verifies a patient's benefits with a live representative. Built on
[LiveKit Agents](https://docs.livekit.io/agents/) with LiveKit Inference for
the models and ElevenLabs for the voice. It runs in production, placing real
benefit-verification calls for outpatient therapy providers in the US.

## What a call looks like

A call has three phases, and each is its own agent so the prompt, the model, and
the turn-taking settings match what the line is doing at that moment.

1. **Navigator** (`src/navigator.py`, `src/prompts/navigator.md`). A phone menu
   is a recording that pauses between options, so the agent waits well past a
   pause before acting. From the transcript alone it decides to stay quiet, say
   a menu option, key digits over DTMF, or hand off. Nothing second-guesses the
   model; the transcript is the only input.
2. **Hold** (`HoldAgent`, same file). Once the system says a representative is
   coming, nothing pauses any more: the next voice is a person finishing a
   sentence. A transfer to another phone system (BlueCard's to the member's own
   plan) stays in the navigator, since that system pauses and asks like a menu. The
   model declares this transition by calling a tool, rather than the code
   guessing it from keywords, and the wait drops to conversational timing.
3. **Interview** (`src/interview.py`, `src/prompts/verification.md`). Reached
   only by handoff, so it starts mid-conversation with what the representative
   already said. It asks the benefit questions, reads identifiers back the way
   a person writing them down needs to hear them, and closes with a dedicated
   task (`src/call_reference.py`) that will not hang up until the
   representative confirms a call reference or states none exists.

The worker also records room audio to S3 through LiveKit Egress
(`src/recording.py`) and saves the native session report, stamped with when the
payer answered and what the closing confirmed (`src/report.py`). The report
leaves out the events that repeat what it already holds: the running usage
total the SDK records about once a second, and copies of chat history items
and of the tool calls among them. A backend owns
everything after that: reading the report, extracting the benefits, and
deciding what to do with them.

## Design notes worth reading

The [decision log](docs/decisions.md) records the rationale for the current
code, its implementation history, earlier measurements, and the unverified
BVCTelephony comparison.

- **Identifiers are spoken as words with pauses**, not as digit strings
  (`src/prompts/formatting.py`). "1234567893" becomes "one, two, three ...
  four, five, six ... seven, eight, nine, three". Letters are NATO-spelled. The
  groupings were measured against the TTS by listening, not assumed.
- **Handoffs carry context.** The interview does not begin at silence; it
  inherits the navigator's chat history so the representative is never asked
  to repeat themselves.
- **Every model has a fallback**, and so does the voice. LLM, STT and TTS each
  run behind a `FallbackAdapter` (`src/agent.py`); voice settings and the TTS
  chain live in `src/voices.py`.
- **Tracing only ships to an approved destination.** The worker refuses to
  export spans anywhere but the HIPAA region of Langfuse, and reads none of the
  ambient `OTEL_*` variables that could redirect or relabel them (`src/tracing.py`).
- **The agent discloses that it is automated** when asked, and never claims to
  be a person or a named employee (`src/prompts/__init__.py`). It answers a
  "live representative" check with just "Yes."; explicit questions about being
  human, AI, or automated still receive the disclosure.

## Testing

Tests are grouped by responsibility:

- `test/interview/`: representative conversations, corrections, and closing.
- `test/navigator/`: phone menus, authentication, and IVR behavior.
- `test/call_flow/`: phase transitions, handoffs, and the shared opening contract.
- Root-level test files: shared formatting, dispatch, recording, reporting, and
  other call infrastructure.

Shared fixtures and collection rules live in `test/conftest.py`; transcript
replay and assertion helpers live in `test/support/`. Keep fixtures needed by
multiple suites in the root `conftest.py` so sibling folders can use them.

Model behavior is measured, not asserted once. `test/` has three kinds of test:

- **Offline** tests cover formatting, dispatch parsing, report and recording
  plumbing, and the SDK surface the agents depend on. Deterministic, run on
  every PR with `--offline`.
- **Live** tests replay real call transcripts (with synthetic identifiers) into
  the agents and check what the model does at a specific turn: which menu option
  it speaks, whether it presses fax when a fax is offered, whether it recognizes
  its own authentication behind a mis-heard name. Marked `live` automatically
  by `test/conftest.py` for any test that touches a model. A failed live test is
  rerun once before CI goes red.
- **Capability probes** (`-m capability`) measure a model's judgment at a turn
  where the right answer is undecided. A pass or fail there is a measurement,
  not a bug, and they are skipped unless asked for.

Known-flaky tests are **quarantined** (`-m quarantine`), excluded from the PR
gate, and measured by a nightly run, which runs every live suite several
times and prints a pass rate per test (`src/pass_rates.py`). A test that slips
from 100% to 80% shows up there even when each PR run happened to pass.

```bash
uv sync
uv run pytest --offline          # deterministic suite
uv run pytest                    # plus the live suites (needs LiveKit credentials)
uv run pytest test/interview/     # interview tests
uv run pytest test/navigator/     # navigator tests
uv run pytest test/call_flow/     # transitions between agents
uv run pytest test/interview/ --offline
uv run pytest test/navigator/ -m "live and not quarantine"
LK_TEST_MODEL=openai/gpt-6-luna LK_TEST_REASONING=low uv run pytest   # compare a different model
```

## Running it

Copy `.env.example` to `.env` and fill it in. You need a LiveKit Cloud project
with a SIP outbound trunk, an ElevenLabs API key, and an S3-compatible bucket
for reports and audio.

```bash
uv run python src/agent.py console   # talk to the agent locally, no phone call
uv run python src/agent.py dev       # register as a worker against your LiveKit project
```

A call is triggered by an explicit agent dispatch whose metadata is the JSON in
`examples/call_spec.json` (schema in `src/dispatch.py`). The worker dials the
payer over SIP, runs the three phases, and shuts down when the call ends.

Deploy with `lk agent deploy`; the `Dockerfile` is what LiveKit Cloud builds.
`livekit.toml` is intentionally not committed: it names one deployment, and
each operator has their own.

## Configuration

| Variable | Purpose |
| --- | --- |
| `VOICE_CALL_AGENT_NAME` | Name the worker registers under; dispatches target it. |
| `TRACING_SERVICE_NAME` | OTel `service.name` on every span. |
| `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET` | LiveKit project. |
| `SIP_TRUNK_ID` | Outbound SIP trunk used to dial. |
| `SESSION_REPORT_BUCKET`, `AUDIO_RECORDING_BUCKET`, `S3_*`, `AWS_*` | Where reports and audio land. |
| `ELEVEN_API_KEY` | Primary voice. |
| `LANGFUSE_*` | Optional tracing. Only the HIPAA region is accepted. |

## Log forwarding

The agent uses Python logging. Choose where to collect its runtime logs in your
deployment configuration; no logging-provider SDK is required in the agent.

For agents deployed on **LiveKit Cloud**, [log drains](https://docs.livekit.io/deploy/agents/log-drains/)
forward stdout and stderr through a separate sidecar. Configure the destination
with deployment secrets. For example, to send logs to Sentry, run this from the
directory containing the target deployment's `livekit.toml`:

```bash
lk agent update-secrets --secrets "SENTRY_DSN=your-sentry-dsn"
```

Updating secrets restarts the deployed agent.

LiveKit Cloud also supports CloudWatch, Datadog, New Relic, Splunk, Google Cloud,
and syslog destinations; see the log-drain guide for each provider's secrets and
permissions. For **self-hosted agents**, configure your hosting platform or log
collector to route stdout and stderr to your preferred service. Setting
`SENTRY_DSN` alone does not enable forwarding outside LiveKit Cloud.

Log drains forward what the process writes. Keep patient data, transcripts,
credentials, and sensitive exception details out of runtime logs, and review
the chosen destination before enabling forwarding for clinical calls. These
drains are separate from the optional Langfuse tracing configured above.

## Status and license

See [CONTRIBUTING.md](CONTRIBUTING.md) for development setup and pull request
checks, and [SECURITY.md](SECURITY.md) to report vulnerabilities privately.

This is the code as it runs in production at [Solum](https://getsolum.com),
published with the company's permission. MIT licensed; see `LICENSE`.
