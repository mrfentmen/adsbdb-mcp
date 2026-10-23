"""adsbdb-mcp — MCP server over the adsbdb.com open aviation database.

adsbdb is a free, keyless, read-only API for civil aviation lookups:
aircraft by registration, callsign → flight route (airline + origin +
destination airports), airline records, and mode-s hex → registration.
This server exposes those lookups to LLM clients.
"""

from __future__ import annotations

import asyncio
import re

import httpx
from mcp import types
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import TextContent
from starlette.applications import Starlette
from starlette.routing import Mount, Route
from mcp.server.sse import SseServerTransport
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager

BASE_URL = "https://api.adsbdb.com/v0"
USER_AGENT = "adsbdb-mcp/0.1 (MCP server; open aviation database)"
TIMEOUT = 30.0

app = Server("adsbdb-mcp")

_REG_RE = re.compile(r"^[A-Za-z0-9-]{2,10}$")
_MODE_S_RE = re.compile(r"^[0-9A-Fa-f]{6}$")
_CALLSIGN_RE = re.compile(r"^[A-Za-z0-9]{3,10}$")
_ICAO_AIRLINE_RE = re.compile(r"^[A-Za-z]{3}$")
_IATA_AIRLINE_RE = re.compile(r"^[A-Za-z0-9]{2}$")


# ----- fetching -----------------------------------------------------------------


async def adsbdb_get(path: str) -> dict | None:
    """GET an adsbdb endpoint; return the parsed JSON or None on 404."""
    last_error = ""
    async with httpx.AsyncClient(timeout=TIMEOUT, headers={"User-Agent": USER_AGENT}) as client:
        for attempt in range(3):
            try:
                r = await client.get(f"{BASE_URL}{path}")
                if r.status_code == 404:
                    return None
                if r.status_code in (429, 500, 502, 503, 504):
                    last_error = f"HTTP {r.status_code}"
                elif r.status_code == 200:
                    try:
                        return r.json()
                    except ValueError:
                        last_error = "non-JSON response body"
                else:
                    last_error = f"HTTP {r.status_code}"
            except (httpx.TimeoutException, httpx.TransportError) as e:
                last_error = f"{type(e).__name__}: {e}"
            await asyncio.sleep(2 * (attempt + 1))
    raise ValueError(f"adsbdb query failed after retries: {last_error}")


# ----- parsing / formatting ------------------------------------------------------


def format_aircraft(a: dict) -> str:
    lines = [f"## Aircraft {a.get('registration', '?')}", ""]
    lines.append(f"- Type: {a.get('manufacturer', '?')} {a.get('type', '')} (ICAO: {a.get('icao_type', '?')})")
    lines.append(f"- Mode-S hex: {a.get('mode_s', '?')}")
    lines.append(f"- Registered owner: {a.get('registered_owner', '?')}")
    lines.append(f"- Country: {a.get('registered_owner_country_name', '?')}")
    if a.get("registered_owner_operator_flag_code"):
        lines.append(f"- Operator flag code: {a['registered_owner_operator_flag_code']}")
    if a.get("url_photo_thumbnail"):
        lines.append(f"- Photo: {a['url_photo']}")
    return "\n".join(lines)


def format_airport(tag: str, ap: dict) -> list[str]:
    lines = [f"- {tag}: {ap.get('icao_code') or ap.get('iata_code') or '?'}"
             f" ({ap.get('municipality', '?')}, {ap.get('country_name', '?')})"]
    if ap.get("latitude") is not None:
        lines.append(f"    coords: {ap['latitude']}, {ap['longitude']}  elevation: {ap.get('elevation')} ft")
    return lines


def format_flightroute(fr: dict) -> str:
    lines = [f"## Flight route for callsign {fr.get('callsign', '?')}", ""]
    airline = fr.get("airline") or {}
    if airline:
        lines.append(f"- Airline: {airline.get('name', '?')} ({airline.get('icao', '?')}/"
                     f"{airline.get('iata') or '-'}) — {airline.get('country', '?')}, radio: {airline.get('callsign', '?')}")
    if fr.get("origin"):
        lines.extend(format_airport("Origin", fr["origin"]))
    if fr.get("destination"):
        lines.extend(format_airport("Destination", fr["destination"]))
    return "\n".join(lines)


def format_airlines(airlines: list[dict]) -> str:
    lines = [f"## Airlines ({len(airlines)} found)", ""]
    for a in airlines:
        lines.append(f"- {a.get('name', '?')} — ICAO {a.get('icao', '?')} / IATA {a.get('iata') or '-'}"
                     f" — {a.get('country', '?')} (radio: {a.get('callsign', '?')})")
    return "\n".join(lines)


# ----- tool spec -----------------------------------------------------------------

LIST_TOOLS_SPEC = [
    ("lookup_aircraft", "Look up an aircraft by its registration (tail number), e.g. 'N458MC'.",
     {"registration": {"type": "string", "description": "Aircraft registration, e.g. 'N458MC', 'G-XLEA'."}}),
    ("lookup_callsign", "Resolve a flight callsign to airline, origin and destination airports.",
     {"callsign": {"type": "string", "description": "Flight callsign, e.g. 'SWA1522', 'DLH441'."}}),
    ("lookup_airline", "Look up an airline by ICAO (3 letters) or IATA (2 chars) code.",
     {"code": {"type": "string", "description": "Airline ICAO code ('DLH', 'SWA', 'AAL') or IATA code ('LH', 'WN')."}}),
    ("mode_s_to_registration", "Convert a 6-hex-digit Mode-S/ICAO transponder code to its registration.",
     {"mode_s": {"type": "string", "description": "Mode-S hex code, e.g. 'A590EA'."}}),
    ("flight_overview", "One-shot flight summary: callsign → airline + origin + destination in a compact form.",
     {"callsign": {"type": "string", "description": "Flight callsign, e.g. 'AAL100'."}}),
]


@app.list_tools()
async def list_tools() -> list[types.Tool]:
    return [
        types.Tool(name=name, description=description, inputSchema={"type": "object", "properties": props})
        for name, description, props in LIST_TOOLS_SPEC
    ]


async def call_tool_implementation(name: str, arguments: dict) -> str:
    if name == "lookup_aircraft":
        reg = (arguments.get("registration") or "").strip().upper()
        if not _REG_RE.fullmatch(reg):
            return "Error: registration must be 2-10 letters/digits/hyphens."
        data = await adsbdb_get(f"/aircraft/{reg}")
        if not data:
            return f"No aircraft found for registration '{reg}'."
        return format_aircraft(data["response"]["aircraft"])

    if name in ("lookup_callsign", "flight_overview"):
        cs = (arguments.get("callsign") or "").strip().upper()
        if not _CALLSIGN_RE.fullmatch(cs):
            return "Error: callsign must be 3-10 letters/digits (e.g. 'SWA1522')."
        data = await adsbdb_get(f"/callsign/{cs}")
        if not data:
            return f"No route found for callsign '{cs}'."
        fr = data["response"]["flightroute"]
        out = format_flightroute(fr)
        if name == "flight_overview":
            origin = fr.get("origin") or {}
            dest = fr.get("destination") or {}
            airline = fr.get("airline") or {}
            out = "\n".join([
                f"## Flight {cs}",
                "",
                f"- Airline: {airline.get('name', '?')} ({airline.get('iata') or airline.get('icao', '?')})",
                f"- Route: {origin.get('icao_code') or origin.get('iata_code') or '?'} "
                f"({origin.get('municipality', '?')}) → "
                f"{dest.get('icao_code') or dest.get('iata_code') or '?'} ({dest.get('municipality', '?')})",
                f"- Origin coords: {origin.get('latitude')}, {origin.get('longitude')}",
                f"- Destination coords: {dest.get('latitude')}, {dest.get('longitude')}",
            ])
        return out

    if name == "lookup_airline":
        code = (arguments.get("code") or "").strip().upper()
        if not (_ICAO_AIRLINE_RE.fullmatch(code) or _IATA_AIRLINE_RE.fullmatch(code)):
            return "Error: code must be a 3-letter ICAO or 2-char IATA airline code."
        data = await adsbdb_get(f"/airline/{code}")
        if not data:
            return f"No airline found for code '{code}'."
        return format_airlines(data["response"])

    if name == "mode_s_to_registration":
        mode_s = (arguments.get("mode_s") or "").strip().upper()
        if not _MODE_S_RE.fullmatch(mode_s):
            return "Error: mode_s must be a 6-hex-digit code, e.g. 'A590EA'."
        data = await adsbdb_get(f"/mode-s/{mode_s}")
        if not data:
            return f"No aircraft found for Mode-S '{mode_s}'."
        reg = data["response"]
        return f"Mode-S {mode_s} → registration {reg}"

    return f"Unknown tool: {name}"


@app.call_tool()
async def call_tool(name: str, arguments: dict) -> list[TextContent]:
    try:
        text = await call_tool_implementation(name, arguments or {})
    except ValueError as e:
        text = f"Error: {e}"
    except Exception as e:
        text = f"Error: {type(e).__name__}: {e}"
    return [TextContent(type="text", text=text)]


async def _serve_stdio() -> None:
    async with stdio_server() as (read_stream, write_stream):
        await app.run(read_stream, write_stream, app.create_initialization_options())


def build_sse_app(message_path: str = "/messages/", sse_path: str = "/sse") -> Starlette:
    """Serve the MCP server over SSE (for remote clients)."""
    sse = SseServerTransport(message_path)

    async def handle_sse(request):
        async with sse.connect_sse(request.scope, request.receive, request._send) as streams:
            await app.run(streams[0], streams[1], app.create_initialization_options())

    return Starlette(
        routes=[Route(sse_path, handle_sse), Mount(message_path, app=sse.handle_post_message)],
    )


def build_streamable_http_app() -> Starlette:
    """Serve the MCP server over streamable HTTP (for remote clients)."""
    manager = StreamableHTTPSessionManager(app=app, json_response=True, stateless=True)

    async def handle_http(request):
        await manager.handle_request(request.scope, request.receive, request._send)

    return Starlette(
        routes=[Route("/mcp", handle_http, methods=["GET", "POST"], name="mcp")],
        lifespan=lambda app_ctx: manager.run(),
    )


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="adsbdb-mcp: open aviation database MCP server")
    parser.add_argument("--transport", choices=["stdio", "sse", "http"], default="stdio")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()

    if args.transport == "stdio":
        import anyio
        anyio.run(_serve_stdio)
    else:
        import uvicorn
        http_app = build_sse_app() if args.transport == "sse" else build_streamable_http_app()
        uvicorn.run(http_app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
