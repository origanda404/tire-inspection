"""LAN opt-in preserves same-origin checks and uses only temporary test data."""
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from field_app.server import create_app, lan_address, main


class Camera:
    device = None
    def close(self):
        pass


class LanTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.app = create_app(self.directory.name, camera=Camera(), lan_ip='192.168.1.25')
    def tearDown(self):
        self.directory.cleanup()
    def client(self, peer='192.168.1.50', base='http://192.168.1.25:8765'):
        return TestClient(self.app, base_url=base, client=(peer, 12345))
    def test_lan_ui_and_same_origin_session(self):
        with self.client() as client:
            self.assertEqual(client.get('/').status_code,200)
            self.assertEqual(client.get('/app.js').status_code,200)
            self.assertEqual(client.get('/api/health').status_code,200)
            response=client.post('/api/sessions',headers={
                'X-Tire-Client':'field-ui','Origin':'http://192.168.1.25:8765',
                'Sec-Fetch-Site':'same-origin'},json={'tire_id':'LAN-TEST','operator':'test','source':'upload'})
            self.assertEqual(response.status_code,200,response.text)
            self.assertEqual(client.get('/api/sessions/'+response.json()['id']).status_code,200)
    def test_untrusted_host_origin_and_missing_header_rejected(self):
        with self.client() as client:
            self.assertEqual(client.get('/api/health',headers={'Host':'attacker.example:8765'}).status_code,403)
            self.assertEqual(client.post('/api/sessions',headers={'Origin':'http://attacker.example',
                'X-Tire-Client':'field-ui'},json={}).status_code,403)
            self.assertEqual(client.post('/api/sessions',json={}).status_code,403)
            self.assertEqual(client.get('/api/camera/preview',headers={'Sec-Fetch-Site':'cross-site'}).status_code,403)
    def test_public_peer_cannot_spoof_forwarded_headers(self):
        with self.client(peer='8.8.8.8') as client:
            self.assertEqual(client.get('/api/health',headers={
                'X-Forwarded-For':'192.168.1.50','X-Forwarded-Host':'192.168.1.25'}).status_code,403)
    def test_loopback_diagnostics_remain_accessible(self):
        with self.client(peer='127.0.0.1',base='http://127.0.0.1:8765') as client:
            self.assertEqual(client.get('/api/health').status_code,200)
    def test_lan_is_not_enabled_by_default(self):
        with tempfile.TemporaryDirectory() as directory:
            app=create_app(directory,camera=Camera())
            with TestClient(app,base_url='http://192.168.1.25:8765') as client:
                self.assertEqual(client.get('/api/health').status_code,403)
    def test_invalid_addresses_and_launcher_binding(self):
        for address in ('0.0.0.0','8.8.8.8','127.0.0.1','::1','example.com','192.168.1.25:8765'):
            with self.assertRaises(ValueError):
                lan_address(address)
        for address in ('10.0.0.5','172.16.2.3','192.168.1.25'):
            self.assertEqual(lan_address(address),address)
        with patch('field_app.server.create_app') as factory, patch('uvicorn.run') as run:
            main(['--lan-ip','192.168.1.25','--data-dir',self.directory.name])
            self.assertEqual(run.call_args.kwargs['host'],'0.0.0.0')
            self.assertFalse(run.call_args.kwargs['proxy_headers'])
            self.assertEqual(factory.call_args.kwargs['lan_ip'],'192.168.1.25')
            main([])
            self.assertEqual(run.call_args.kwargs['host'],'127.0.0.1')

    def test_lan_flag_accepts_changed_private_ip(self):
        app = create_app(self.directory.name, camera=Camera(), lan=True)
        for host, peer, expected in (
            ('192.168.1.143', '192.168.1.50', 200),
            ('192.168.1.144', '192.168.1.50', 200),
            ('example.com', '192.168.1.50', 403),
            ('192.168.1.144', '8.8.8.8', 403),
        ):
            with TestClient(app, base_url=f'http://{host}:8765', client=(peer, 12345)) as client:
                self.assertEqual(client.get('/').status_code, expected)
        with patch('uvicorn.run') as run:
            main(['--lan', '--data-dir', self.directory.name])
            self.assertEqual(run.call_args.kwargs['host'], '0.0.0.0')
