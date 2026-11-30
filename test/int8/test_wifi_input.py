"""TLS pin/token validation, bounded input, and hotspot address selection."""
import io
import queue
from pathlib import Path
import socket
import ssl
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from unittest.mock import Mock

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'model/sensor_distilled'))
from wifi_input import TlsSession,phone_route,WifiAppPhoneReader


class WifiInputTests(unittest.TestCase):
    def test_wrong_app_source_rejected_before_ready(self):
        reader=WifiAppPhoneReader.__new__(WifiAppPhoneReader)
        reader.app_manifest={'source_sha256':'expected'}
        with self.assertRaises(ValueError):
            reader.handle({'kind':'ready','source_sha256':'different','pid':123})

    def test_reconnect_without_usb_preserves_existing_stream(self):
        from live_pc import Window
        window=Window.__new__(Window)
        window.reader=Mock();window.reader.usb_device.side_effect=RuntimeError('No USB')
        events=queue.Queue();window.reader.emit.side_effect=events.put
        window.transport=Mock();window.transport.get.return_value='Wi-Fi'
        window.reconnect_pending=False;window.light=Mock();window.connect_phone=Mock()
        window.reconnect();window.event(events.get(timeout=2))
        window.reader.close.assert_not_called();window.connect_phone.assert_not_called()
        self.assertFalse(window.reconnect_pending)
        self.assertIn('当前连接已保留',window.light.set.call_args.args[0])

    def test_reconnect_with_usb_uses_selected_transport(self):
        from live_pc import Window
        window=Window.__new__(Window)
        window.reader=Mock();events=queue.Queue();window.reader.emit.side_effect=events.put
        window.transport=Mock();window.transport.get.return_value='Wi-Fi'
        window.reconnect_pending=False;window.light=Mock();window.connect_phone=Mock()
        window.reconnect();window.event(events.get(timeout=2))
        window.connect_phone.assert_called_once_with('Wi-Fi')

    def test_hotspot_selected_instead_of_other_wifi_network(self):
        output='''42: wlan0: <UP>
    inet 10.7.1.2/16 scope global wlan0
44: wlan1: <UP>
    inet 192.168.43.1/24 scope global wlan1
45: rmnet0: <UP>
    inet 10.0.0.2/24 scope global rmnet0
'''
        with patch('wifi_input.lan_route',return_value='192.168.43.90'):
            self.assertEqual(phone_route(output),('192.168.43.1','192.168.43.90'))

    def test_no_shared_wifi_network_rejected(self):
        with patch('wifi_input.lan_route',return_value='192.168.43.90'):
            with self.assertRaises(RuntimeError):
                phone_route('42: wlan0: <UP>\n    inet 10.7.1.2/16 scope global wlan0')

    def test_bounded_messages_and_eof(self):
        for data in (b'x'*4097,b'[]\n'):
            with self.assertRaises(ValueError):TlsSession.message(io.BytesIO(data))
        with self.assertRaises(EOFError):TlsSession.message(io.BytesIO(b'{"kind":"sensor"}'))
        with self.assertRaises(EOFError):TlsSession.message(io.BytesIO(b''))

    def exchange(self,mode):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.serialization import pkcs12
        session=TlsSession('127.0.0.1','127.0.0.1')
        key,cert,_=pkcs12.load_key_and_certificates(__import__('base64').b64decode(session.phone_keys),session.token.encode())
        with tempfile.TemporaryDirectory() as directory:
            cert_path=Path(directory)/'cert';key_path=Path(directory)/'key'
            cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
            key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
            context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);context.load_cert_chain(cert_path,key_path)
            listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen(1);listener.settimeout(5)
            session.port=listener.getsockname()[1]
            if mode=='pin':session.pin='0'*64
            if mode=='certificate':session.context=TlsSession('127.0.0.1','127.0.0.1').context
            failures=[]
            def server():
                try:
                    with listener.accept()[0] as raw:
                        raw.settimeout(3)
                        with context.wrap_socket(raw,server_side=True) as connection:
                            with connection.makefile('rb') as stream:
                                token=stream.readline(66).strip().decode()
                                if not token:return
                                if mode=='token':token='0'*64
                                connection.sendall(('{"kind":"hello","token":"'+token+'"}\n').encode())
                except (OSError,ValueError) as exc:failures.append(type(exc).__name__)
            worker=threading.Thread(target=server);worker.start()
            try:
                if mode=='valid':
                    stream=session.connect(threading.Event());stream.close()
                else:
                    with self.assertRaises((ssl.SSLError,ValueError)):
                        session.connect(threading.Event())
            finally:
                session.close();worker.join(timeout=5);listener.close()
            self.assertFalse(worker.is_alive())
            if mode=='valid':self.assertEqual(failures,[])

    def test_valid_pinned_tls_and_token(self):self.exchange('valid')
    def test_wrong_pin_rejected(self):self.exchange('pin')
    def test_untrusted_certificate_rejected(self):self.exchange('certificate')
    def test_wrong_token_rejected(self):self.exchange('token')


if __name__=='__main__':unittest.main()
