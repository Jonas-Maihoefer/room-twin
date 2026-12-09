# lr-deepagents

`DeepAgentsHarness` ersetzt Claude Code / Codex als Agent-Harness von LiteReality-Agent (Issue #28).
Gebaut auf LangChain Deep Agents. Upstream-Code bleibt unverändert.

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
Windows paths are passed as Docker Desktop bind mounts and translated to container paths for the
agent. Build the image from the repository root:

```powershell
docker build -f experiments/litereality-agent-poc/deepagents_harness/Dockerfile.execution `
  -t room-twin/litereality-exec:blender-4.2.3 `
  experiments/litereality-agent-poc/deepagents_harness
```

The upstream installer gives each procedural job its GLB directory as `cwd`, mounts the reference
image and upstream skill package read-only, and exposes the trusted `fetch_material` capability for
controlled texture retrieval. The container itself stays offline.

## Bekannte Grenzen

- The Docker-backed `Bash` path is isolated, but this does not yet sandbox every upstream capability
  or MCP implementation that may launch Python/Blender. Do not treat those host-side tools as safe
  for untrusted code until their execution is routed through this container too.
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

`tests/test_upstream.py` läuft gegen den echten LiteReality-Agent und wird übersprungen, wenn er fehlt.
