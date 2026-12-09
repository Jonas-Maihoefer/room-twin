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

## Bekannte Grenzen

- **Keine OS-Sandbox.** Der Schutz ist eine Pfadprüfung. Hardlinks, Race Conditions und Windows-Eigenheiten sind nicht abgedeckt. Kein `Bash`-Werkzeug.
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
