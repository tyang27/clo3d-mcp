import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from clo3d_mcp.client import CloClient, CloBridgeError, CloNotConnected

class Socket:
    def __init__(self, mode): self.mode = mode
    def __enter__(self): return self
    def __exit__(self, *args): pass
    def settimeout(self, value): pass
    def sendall(self, data):
        request = json.loads(data)
        assert request['token'] == 'test-token'
        response = json.dumps({'id': 'wrong' if self.mode == 'wrong' else request['id'], 'ok':True,'result':42}).encode()
        self.chunks = [response[:8], response[8:] + (b'' if self.mode == 'truncated' else b'\n'), b'']
    def recv(self, count): return self.chunks.pop(0)

class ClientTests(unittest.TestCase):
    def setUp(self):
        state = tempfile.TemporaryDirectory()
        self.addCleanup(state.cleanup)
        self.token = Path(state.name) / 'bridge_token'
        self.token.write_text('test-token')
        env = patch.dict(os.environ, {'CLO_MCP_STATE': state.name})
        env.start()
        self.addCleanup(env.stop)
    def test_missing_token(self):
        self.token.unlink()
        with patch('socket.create_connection',return_value=Socket('ok')):
            with self.assertRaisesRegex(CloNotConnected, 'token'): CloClient().ping()
    def test_fragmented(self):
        with patch('socket.create_connection',return_value=Socket('ok')):
            self.assertEqual(CloClient().ping(),42)
    def test_wrong_id_and_truncation(self):
        for mode in ('wrong','truncated'):
            with patch('socket.create_connection',return_value=Socket(mode)):
                with self.assertRaises(CloBridgeError): CloClient().ping()
