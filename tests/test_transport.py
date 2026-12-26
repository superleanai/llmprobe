"""Tests for the transport probe (IPV6 / H2 / H3) and its report rendering."""
import socket
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import probe_inference as pi


def _version_negotiation(dcid: bytes, scid: bytes, versions: list[int]) -> bytes:
    return (bytes([0x80]) + b"\0\0\0\0" + bytes([len(dcid)]) + dcid
            + bytes([len(scid)]) + scid + b"".join(v.to_bytes(4, "big") for v in versions))


def test_quic_probe_packet_is_a_padded_greased_long_header():
    pkt = pi._quic_probe_packet(b"D" * 8, b"S" * 8)

    assert len(pkt) == 1200
    assert pkt[0] & 0xC0 == 0xC0
    assert pkt[1:5] == (0x1A2A3A4A).to_bytes(4, "big")
    assert pkt[5] == 8 and pkt[6:14] == b"D" * 8
    assert pkt[14] == 8 and pkt[15:23] == b"S" * 8


def test_version_negotiation_parsed_when_it_echoes_our_scid():
    reply = _version_negotiation(b"S" * 8, b"D" * 8, [1, 0xFF00001D])

    assert pi._quic_parse_version_negotiation(reply, b"S" * 8) == [1, 0xFF00001D]
    assert pi._quic_parse_version_negotiation(reply, b"X" * 8) is None
    assert pi._quic_parse_version_negotiation(b"\x40" + reply[1:], b"S" * 8) is None


def test_quic_listener_names_versions_and_drops_grease(monkeypatch):
    def fake_send(family, address, port, packet):
        scid = packet[15:23]
        return _version_negotiation(scid, packet[6:14], [0x6B3343CF, 1, 0x7A8A9AAA, 0xFF00001D])

    monkeypatch.setattr(pi, "_quic_send", fake_send)

    q = pi._quic_listener(socket.AF_INET, "192.0.2.1", 443)

    assert q["listener"] is True
    assert q["versions"] == ["QUIC v2", "QUIC v1", "draft-29"]


def test_quic_listener_no_reply(monkeypatch):
    monkeypatch.setattr(pi, "_quic_send", lambda *a: None)

    q = pi._quic_listener(socket.AF_INET, "192.0.2.1", 443)

    assert q["listener"] is False and "no UDP reply" in q["note"]


def _measured(**over):
    t = {
        "host": "api.example.com", "port": 443, "tls": True,
        "dns": {"ipv4": ["192.0.2.1"], "ipv6": ["2001:db8::1"]},
        "connect": {"ipv4": {"address": "192.0.2.1", "connected": True, "alpn": "h2",
                             "tls_version": "TLSv1.3", "connect_ms": 5},
                    "ipv6": {"address": "2001:db8::1", "connected": True, "alpn": "h2",
                             "tls_version": "TLSv1.3", "connect_ms": 6}},
        "alt_svc": {"status": 401, "header": 'h3=":443"; ma=86400'},
        "quic": {"ipv4": {"address": "192.0.2.1", "listener": True, "versions": ["QUIC v1"]}},
    }
    t.update(over)
    return pi._transport_merge(t)


def test_reduce_all_yes():
    t = _measured()

    assert t["ipv6_mode"] == "reachable"
    assert t["http2"] is True
    assert t["h3_advertised"] is True
    assert t["quic_listener"] is True
    assert pi._h3_cell(t).startswith("yes")


def test_missing_local_ipv6_route_is_untested_not_unreachable():
    t = _measured(connect={
        "ipv4": {"address": "192.0.2.1", "connected": True, "alpn": "http/1.1"},
        "ipv6": {"address": "2001:db8::1", "connected": None,
                 "note": "probe host has no IPV6 route"}})

    assert t["ipv6_mode"] == "untested"
    assert "untested" in pi._ipv6_cell(t)
    assert t["http2"] is False
    assert pi._h2_cell(t) == "no (ALPN `http/1.1`)"


def test_no_aaaa_and_failed_handshake():
    assert _measured(dns={"ipv4": ["192.0.2.1"], "ipv6": []})["ipv6_mode"] == "no_aaaa"
    failed = _measured(connect={"ipv6": {"address": "2001:db8::1", "connected": False,
                                         "error": "TimeoutError: timed out"}})
    assert failed["ipv6_mode"] == "unreachable"


def test_alt_svc_h3_detection():
    assert _measured(alt_svc={"header": 'h3-29=":443", h2=":443"'})["h3_advertised"]
    assert not _measured(alt_svc={"header": 'h2=":443"'})["h3_advertised"]
    assert not _measured(alt_svc={"header": None})["h3_advertised"]


def test_report_rows_and_section():
    md = pi.render_markdown_report({"model": "m", "endpoint": "https://api.example.com/v1",
                                    "status": "ok", "transport_test": _measured()})

    assert "| `IPV6` | yes (`2001:db8::1`) |" in md
    assert "| `H2` | yes (ALPN `h2`) |" in md
    assert "## Transport (`IPV6`, `H2`, `H3`)" in md
    assert "| IPV6 | `2001:db8::1` | ok, 6 ms connect | h2 | TLSv1.3 | — |" in md


def test_report_old_json_has_no_data_and_script_target_errors(monkeypatch):
    old = pi.render_markdown_report({"model": "m", "endpoint": "e", "status": "ok"})
    assert f"| `H3` | *({pi._NO_DATA_NOTE})* |" in old

    monkeypatch.setattr(pi, "ENDPOINT", "/usr/local/bin/wrapper.py")
    err = pi.transport_test_round()
    assert "does not apply" in err["error"]


def test_raw_requests_name_a_client(monkeypatch):
    """Cloudflare answers 403 `error code: 1010` to urllib's default User-Agent."""
    seen = []

    def urlopen(req, timeout):
        seen.append(req.get_header("User-agent"))
        raise OSError("offline")

    monkeypatch.setattr(pi.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(pi, "ENDPOINT", "https://x.example/v1")
    monkeypatch.setattr(pi, "_EXTRA_HEADERS", {})
    pi._tdef_post("https://x.example/v1/chat/completions", {}, {})
    pi._cors_run()
    pi._transport_alt_svc()
    assert seen == [pi._USER_AGENT] * 4

    seen.clear()
    monkeypatch.setattr(pi, "_EXTRA_HEADERS", {"user-agent": "mine/1"})
    pi._tdef_post("https://x.example/v1/chat/completions", {}, {})
    assert seen == ["mine/1"]
