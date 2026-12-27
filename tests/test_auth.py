"""The bridge runs nothing for a connection that does not present the session token."""
import json
import os
import socket
import stat
import threading
import time

import pytest
from clo3d_mcp.client import CloBridgeError, CloClient, CloNotConnected
from test_release import load_bridge


@pytest.fixture
def bridge(tmp_path, monkeypatch):
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
    monkeypatch.setenv('CLO_MCP_PORT', str(port))
    b = load_bridge(tmp_path, monkeypatch)
    monkeypatch.setattr(b, '_load_process_events', lambda: True)
    monkeypatch.setattr(b, '_load_ops', lambda force=False: None)
    b.ran = []
    b.HANDLERS['mark'] = lambda params: b.ran.append(params) or 'done'
    thread = threading.Thread(target=b.serve, daemon=True)
    thread.start()
    deadline = time.time() + 5
    while not (tmp_path / 'bridge_status.json').exists() and time.time() < deadline:
        time.sleep(0.01)
    b.thread, b.port, b.token_path = thread, port, tmp_path / 'bridge_token'
    token = b.token_path.read_text()
    yield b
    if thread.is_alive():
        send(port, line(token=token, cmd='stop'))   # the stop file is only polled every 3 s
    thread.join(10)
    assert not thread.is_alive()


def send(port, data):
    with socket.create_connection(('127.0.0.1', port), timeout=5) as s:
        s.sendall(data)
        reply = b''
        try:
            while chunk := s.recv(65536):
                reply += chunk
        except ConnectionResetError:
            pass
    return reply


def line(**extra):
    return (json.dumps({'id': '1', 'cmd': 'mark', **extra}) + '\n').encode()


def test_client_with_token_runs(bridge):
    assert CloClient(port=bridge.port).call('mark', {'n': 1}) == 'done'
    assert bridge.ran == [{'n': 1}]


@pytest.mark.parametrize('extra', [{}, {'token': 'wrong'}, {'token': None}, {'token': ['x']}, {'token': '\ud800é'}])
def test_missing_or_wrong_token_is_refused(bridge, extra):
    reply = send(bridge.port, line(**extra))
    assert b'token' in reply and bridge.token_path.read_bytes() not in reply
    assert bridge.ran == []


def test_http_request_body_is_never_run(bridge):
    # Even with the right token: the first header line already closes the connection.
    body = line(token=bridge.token_path.read_text())
    send(bridge.port, b'POST / HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: text/plain\r\n\r\n' + body)
    assert bridge.ran == []


def test_nothing_runs_after_a_refused_line(bridge):
    send(bridge.port, line() + line(token=bridge.token_path.read_text()))
    assert bridge.ran == []


def test_client_reports_a_refused_token(bridge):
    bridge.token_path.write_text('stale')
    with pytest.raises(CloBridgeError, match='token'):
        CloClient(port=bridge.port).ping()


def test_token_is_private_and_removed_on_stop(bridge):
    assert stat.S_IMODE(os.stat(bridge.token_path).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(bridge.token_path.parent).st_mode) == 0o700
    assert len(bridge.token_path.read_text()) == 64
    assert CloClient(port=bridge.port).call('stop') == {'stopping': True}
    bridge.thread.join(5)
    assert not bridge.token_path.exists()
    with pytest.raises(CloNotConnected):
        CloClient(port=bridge.port).ping()


def test_bridge_refuses_to_start_without_a_token(tmp_path, monkeypatch):
    monkeypatch.setenv('CLO_MCP_PORT', '0')
    b = load_bridge(tmp_path, monkeypatch)
    monkeypatch.setattr(b, '_load_process_events', lambda: True)
    monkeypatch.setattr(b, '_load_ops', lambda force=False: None)
    def fail():
        raise OSError('disk full')
    monkeypatch.setattr(b, 'create_token', fail)
    b.serve()
    assert json.loads((tmp_path / 'bridge_status.json').read_text())['state'] == 'token_error'
