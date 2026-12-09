# lr-deepagents

`DeepAgentsHarness` ersetzt Claude Code / Codex als Agent-Harness von LiteReality-Agent (Issue #28).
Gebaut auf LangChain Deep Agents. Upstream remains pinned; `install_upstream.py` applies the small
PoC integration patches repeatably.

## Benutzung

```python
from lr_deepagents.register import install

install(model_factory)  # model_factory(spec) -> BaseChatModel (kommt aus #29)
```

Danach: `LR_AGENT_PROVIDER=deepagents` (oder `LR_<ROLLE>_PROVIDER=deepagents`).

## Module

| Datei | Aufgabe |
|---|---|
| `harness.py` | `DeepAgentsHarness`: Sitzung ausführen, Ereignisse streamen, genau ein `SessionResult` |
| `sandbox.py` | `PathPolicy`: Lesen/Schreiben nur in erlaubten Ordnern |
| `execution.py` | `Bash` läuft in einem Docker-Container ohne Netzwerk und ohne Host-Umgebungsvariablen |
| `file_tools.py` | `Read`, `Write`, `Edit`, `Glob`, `Grep`, `ls` mit Claude-Code-Namen |
| `capability_tools.py` | render, critic, ... aus der Upstream-Registry als `mcp__cap__<name>` |
| `mcp_tools.py` | SDK-Server aus `extra_mcp` (z. B. `render_object`) als `mcp__<server>__<name>` |
| `guard.py` | Allowlist: nur freigegebene Werkzeuge, auch gegen eingebaute Deep-Agents-Werkzeuge |
| `events.py` | LangChain-Nachrichten -> `AgentMessage` / Blöcke |
| `register.py` | Einhängen in `providers.resolve` |

## Verhalten

- `max_turns` erreicht -> Fehler-Ergebnis. Zeitlimit -> `stopped="wall time budget ..."`, kein Fehler.
- Unbekannte Kosten bleiben `None`.
- `supports`: `inproc_tools`, `restricted`, `images`, `read_events`.
- Coding requests use two bounded OpenAI client retries; LiteLLM retries remain disabled so the
  gateway and client do not multiply retry attempts.

## Ausführungssandbox

Agent-authored commands run only in `room-twin/litereality-exec:blender-4.2.3`. The writable
`SessionSpec.cwd` is mounted at `/workspace`; each other authorized read root is mounted below
`/inputs/` read-only. The container has no network, Docker socket, host environment, or other host
mounts. It drops Linux capabilities, runs as UID 1000, uses a read-only root filesystem, caps
memory/CPU/process count, bounds output, and is forcibly removed after a timeout or cancellation.
Windows paths, including nested paths with spaces, are translated to container paths both in the
initial prompt and in file/capability tool responses. Procedural `fetch_material` reuses the
upstream retrieval tool, stages diffuse/roughness/normal maps under the job's `textures/` directory,
and returns paths usable by Blender in `/workspace`. Build the image from the repository root:

```powershell
docker build -f experiments/litereality-agent-poc/deepagents_harness/Dockerfile.execution `
  -t room-twin/litereality-exec:blender-4.2.3 `
  experiments/litereality-agent-poc/deepagents_harness
```

The upstream installer gives each procedural job its GLB directory as `cwd`, mounts the reference
image and upstream skill package read-only, and exposes the trusted `fetch_material` capability for
controlled texture retrieval. The container itself stays offline. The procedural entry point runs
the pinned upstream GLB geometry probe and reference-completeness check; installer patches make
missing inputs, nonzero exits, invalid output and exceptions fail closed.

## Bekannte Grenzen

- **Deferred to issue #38:** only procedural Bash/Python/Blender runs in Docker. Room.py compilation,
  room rendering, object rebuilding, existing render/compile capabilities, upstream MCP tools, and
  final compilation/publication still run on the host. This is a known security limitation for the
  controlled PoC environment, not a merge blocker; do not use it to process untrusted projects.
- Room-authoring smoke verification is deferred to issue #30. The room capabilities remain host-side.
- `Room.py` wird später von der Pipeline ausgeführt; was der Agent hineinschreibt, läuft dort.
- Capability-Werkzeuge und MCP-Werkzeuge laufen nicht durch die `PathPolicy`.
- Kein Step-Budget/Wind-down (`step_budget`, `step_reserve`) und kein `budget_usd`; `hooks` ist nicht in `supports`, Upstream warnt entsprechend.
- `stdio_mcp` wird nicht unterstützt; `extra_mcp` nur mit SDK-Servern.
- Kein Claude-Code-System-Prompt: Verhalten kann je nach Modell abweichen.
- Ohne installiertes LiteReality-Agent nutzen `harness.py`/`events.py` eigene Ersatz-Klassen.

## Tests

```
pytest
```

The offline suites do not require private credentials or paid API calls. CI checks out the pinned
upstream commit and sets both `LITEREALITY_UPSTREAM_CHECKOUT` and `LR_UPSTREAM_CHECKOUT`; the nine
historically skipped gateway cases are the pinned-upstream VLM tests, which skip when
`LR_UPSTREAM_CHECKOUT` is missing. Without `LITEREALITY_UPSTREAM_CHECKOUT`, the pinned integration
suite fails setup instead of silently passing.
