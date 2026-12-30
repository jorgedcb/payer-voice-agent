# Payer voice agent

A voice AI agent that phones a health insurer, gets through the IVR, waits on hold, and verifies a
patient's benefits with a live representative. Built on [LiveKit Agents](https://docs.livekit.io/agents/).

A call runs three agents in turn: the navigator (`src/navigator.py`), hold, and the interview
(`src/interview.py`). When a person has joined the call's room from a browser, the interview is theirs:
the agent hands the representative over and only keeps the transcript (`src/takeover.py`). Browsers in
the room follow the call line by line (`src/live.py`), and a person can take it at any moment. The
reasoning behind the design is in [docs/decisions.md](docs/decisions.md).

## Running it

Copy `.env.example` to `.env` and fill it in: a LiveKit Cloud project with a SIP outbound trunk, an
ElevenLabs key, and an S3-compatible bucket.

```bash
uv sync
uv run pytest --offline              # deterministic suite
uv run pytest                        # plus the live suites
uv run python src/agent.py console   # talk to the agent locally
```

A call is an agent dispatch whose metadata is like `examples/call_spec.json`.

## Testing

Offline tests are deterministic. Live tests replay real call transcripts, with synthetic identifiers,
into the agents; a failed one is rerun once before CI goes red. Capability probes (`-m capability`)
measure a model's judgment where the right answer is undecided, and are skipped unless asked for.
Known-flaky tests are quarantined (`-m quarantine`), left out of the PR gate, and measured by a
nightly run that prints a pass rate per test.

## License

See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md).

This is the code as it runs in production at [Solum](https://getsolum.com),
published with the company's permission. MIT licensed; see `LICENSE`.
