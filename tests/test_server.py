import json
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

import server

FIXTURES = pathlib.Path(__file__).parent / "fixtures"


def load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


# ----- tool registry -------------------------------------------------------------


def test_list_tools_exposes_all_tools():
    names = {t[0] for t in server.LIST_TOOLS_SPEC}
    assert names == {
        "lookup_aircraft",
        "lookup_callsign",
        "lookup_airline",
        "mode_s_to_registration",
        "flight_overview",
    }


# ----- formatting ----------------------------------------------------------------


def test_format_aircraft_fixture():
    a = load("aircraft.json")["response"]["aircraft"]
    out = server.format_aircraft(a)
    assert out.startswith("## Aircraft N458MC")
    assert "Cessna" in out
    assert "A590EA" in out
    assert "McLane Company Inc" in out


def test_format_aircraft_optional_fields():
    a = {"registration": "X1", "manufacturer": "Boeing", "type": "737", "icao_type": "B737",
         "mode_s": "AABBCC", "registered_owner": "Test", "registered_owner_country_name": "Chile",
         "url_photo_thumbnail": None, "url_photo": None}
    out = server.format_aircraft(a)
    assert "Photo:" not in out  # null photo must not render
    assert "Operator flag code" not in out


def test_format_flightroute_fixture():
    fr = load("callsign.json")["response"]["flightroute"]
    out = server.format_flightroute(fr)
    assert "Southwest Airlines" in out
    assert "Origin" in out and "Destination" in out
    assert "KSTL" in out


def test_format_airlines_fixture():
    out = server.format_airlines(load("airline.json")["response"])
    assert "Lufthansa" in out
    assert "DLH" in out


def test_flight_overview_compact():
    fr = load("callsign.json")["response"]["flightroute"]
    origin, dest = fr.get("origin") or {}, fr.get("destination") or {}
    assert origin.get("icao_code") == "KSTL"


# ----- input validation ----------------------------------------------------------


@pytest.mark.asyncio
async def test_lookup_aircraft_rejects_bad_input():
    out = await server.call_tool_implementation("lookup_aircraft", {"registration": "N@#$"})
    assert out.startswith("Error:")
    out = await server.call_tool_implementation("lookup_aircraft", {})
    assert out.startswith("Error:")


@pytest.mark.asyncio
async def test_lookup_callsign_rejects_short_input():
    out = await server.call_tool_implementation("lookup_callsign", {"callsign": "AB"})
    assert out.startswith("Error:")


@pytest.mark.asyncio
async def test_mode_s_rejects_non_hex():
    out = await server.call_tool_implementation("mode_s_to_registration", {"mode_s": "ZZZZZZ"})
    assert out.startswith("Error:")
    out = await server.call_tool_implementation("mode_s_to_registration", {"mode_s": "A590E"})
    assert out.startswith("Error:")


@pytest.mark.asyncio
async def test_lookup_airline_rejects_bad_length():
    out = await server.call_tool_implementation("lookup_airline", {"code": "DLHX"})
    assert out.startswith("Error:")


@pytest.mark.asyncio
async def test_unknown_tool():
    out = await server.call_tool_implementation("nope", {})
    assert out == "Unknown tool: nope"


# ----- transports (smoke tests) --------------------------------------------------


def test_build_sse_app_routes():
    app_ = server.build_sse_app(sse_path="/sse", message_path="/messages/")
    paths = {getattr(r, "path", None) for r in app_.routes}
    assert "/sse" in paths and "/messages" in paths


def test_build_streamable_http_app_routes():
    app_ = server.build_streamable_http_app()
    paths = {getattr(r, "path", None) for r in app_.routes}
    assert "/mcp" in paths


def test_main_dispatches_stdio_by_default(monkeypatch):
    called = {}
    monkeypatch.setattr("anyio.run", lambda fn: called.setdefault("run", fn.__name__))
    monkeypatch.setattr(sys, "argv", ["adsbdb-mcp"])
    server.main()
    assert called.get("run") == "_serve_stdio"
