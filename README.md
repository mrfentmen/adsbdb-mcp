# adsbdb-mcp

MCP server over the [adsbdb.com](https://www.adsbdb.com/) open aviation database — a free, keyless, read-only API for civil aviation lookups.

**Gap:** no existing MCP server for adsbdb (checked npm, PyPI, awesome-mcp-servers, GitHub — zero hits as of Oct 2026).

## Tools

| Tool | What it does |
|---|---|
| `lookup_aircraft` | Aircraft record by registration (tail number): type, owner, country, mode-s hex, photo |
| `lookup_callsign` | Flight callsign → airline + origin + destination airports with coords |
| `lookup_airline` | Airline record by ICAO (`DLH`) or IATA (`LH`) code |
| `mode_s_to_registration` | 6-hex Mode-S transponder code → aircraft registration |
| `flight_overview` | One-shot compact flight summary from a callsign |

## Usage

```bash
pipx install adsbdb-mcp          # or: pip install adsbdb-mcp

# stdio (default) — for Claude Code / Cursor / any MCP client
adsbdb-mcp

# SSE / streamable HTTP for remote clients
adsbdb-mcp --transport sse --port 8000
adsbdb-mcp --transport http --port 8000
```

Claude Code config:

```json
{"mcpServers": {"adsbdb": {"command": "adsbdb-mcp"}}}
```

No API keys. No configuration. Read-only.

## Development

```bash
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/pytest tests/ -q
```

## Example

```
> lookup_callsign SWA1522
## Flight route for callsign SWA1522

- Airline: Southwest Airlines (SWA/WN) — United States, radio: SOUTHWEST
- Origin: KSTL (St. Louis, United States)
    coords: 38.7487, -90.37  elevation: 618 ft
- Destination: KDEN (Denver, United States)
    coords: 39.8617, -104.673  elevation: 5434 ft
```

MIT licensed.
