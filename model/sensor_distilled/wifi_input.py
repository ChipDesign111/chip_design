"""USB-bootstrapped, certificate-pinned TLS sensor stream over the local LAN.

No network ADB, installed application, phone settings or firewall modifications.
Private keys and authentication tokens are per session and never recorded.
"""
from datetime import datetime, timedelta, timezone
import base64
import hashlib
import hmac
import ipaddress
import json
import re
import secrets
import shlex
import socket
import ssl
import subprocess
import time

from app_paths import tool_assets
from phone_input import PhoneReader, CLASS


def lan_route(phone):
    address=ipaddress.IPv4Address(phone)
    if not address.is_private or address.is_loopback or address.is_link_local:
        raise ValueError('手机必须具有局域网 IPv4 地址')
    # UDP connect selects the route; it sends no sensor or discovery packet.
    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as route:
        route.connect((str(address),9))
        local=route.getsockname()[0]
    own=ipaddress.IPv4Address(local)
    if not own.is_private or own.is_loopback or own.is_link_local:
        raise ValueError('电脑没有通往手机的局域网 IPv4 路由')
    return local


def phone_route(output):
    """Select the directly shared Wi-Fi subnet, including Huawei's wlan1 hotspot."""
    interface='';candidates=[]
    for line in output.splitlines():
        header=re.match(r'^\d+: ([^:@ ]+)',line)
        if header:interface=header[1]
        match=re.search(r'\binet (\d+\.\d+\.\d+\.\d+/\d+)',line)
        if not match or not re.fullmatch(r'(wlan|ap|swlan|wifi)\d+',interface):continue
        endpoint=ipaddress.IPv4Interface(match[1])
        try:host=lan_route(str(endpoint.ip))
        except (OSError,ValueError):continue
        if ipaddress.IPv4Address(host) in endpoint.network:
            candidates.append((endpoint.network.prefixlen,str(endpoint.ip),host))
    if not candidates:raise RuntimeError('手机和电脑没有直接共享的 Wi-Fi 网段，请连接同一局域网或手机热点')
    candidates.sort(reverse=True)
    return candidates[0][1:]


class TlsSession:
    """PC connects to one pinned phone, authenticates, then receives sensors.

    Per-session credentials stay in memory; no key files or PC inbound listener.
    """
    def __init__(self,host,peer):
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.hazmat.primitives.serialization import pkcs12
        from cryptography.x509.oid import NameOID
        self.token=secrets.token_hex(32)
        self.peer=peer
        self.connection=None
        key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
        name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'SensorHAR temporary phone')])
        now=datetime.now(timezone.utc)
        cert=(x509.CertificateBuilder().subject_name(name).issuer_name(name)
              .public_key(key.public_key()).serial_number(x509.random_serial_number())
              .not_valid_before(now-timedelta(minutes=5)).not_valid_after(now+timedelta(days=1))
              .sign(key,hashes.SHA256()))
        self.pin=hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest()
        # Compatibility encryption for Android's API31 PKCS12 provider. The
        # container travels over authorized USB; sensor traffic uses TLS 1.2+.
        encryption=(serialization.PrivateFormat.PKCS12.encryption_builder()
            .kdf_rounds(2000).key_cert_algorithm(pkcs12.PBES.PBESv1SHA1And3KeyTripleDESCBC)
            .hmac_hash(hashes.SHA1()).build(self.token.encode()))
        self.phone_keys=base64.b64encode(pkcs12.serialize_key_and_certificates(
            b'sensor',key,cert,None,encryption)).decode('ascii')
        self.context=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        self.context.minimum_version=ssl.TLSVersion.TLSv1_2
        self.context.check_hostname=False
        self.context.verify_mode=ssl.CERT_REQUIRED
        self.context.load_verify_locations(cadata=cert.public_bytes(serialization.Encoding.PEM).decode())
        self.host=host;self.port=secrets.randbelow(40000)+20000

    @staticmethod
    def message(stream):
        line=stream.readline(4097)
        if not line:raise EOFError('Wi-Fi 数据连接已关闭；重新启动需接回 USB')
        if len(line)>4096:
            raise ValueError('Wi-Fi message exceeds limit')
        if not line.endswith(b'\n'):
            raise EOFError('Wi-Fi 连接在一条消息结束前关闭，当前输出已撤销')
        value=json.loads(line)
        if not isinstance(value,dict):raise ValueError('Expected Wi-Fi event object')
        return value

    def connect(self,stop,timeout=12):
        deadline=time.monotonic()+timeout
        while not stop.is_set() and time.monotonic()<deadline:
            raw=socket.socket(socket.AF_INET,socket.SOCK_STREAM)
            raw.settimeout(1)
            raw.bind((self.host,0))
            try:raw.connect((self.peer,self.port))
            except (ConnectionError,TimeoutError,OSError):
                raw.close();stop.wait(.2);continue
            connection=None;stream=None
            try:
                raw.settimeout(5)
                connection=self.context.wrap_socket(raw,server_hostname=None)
                if not hmac.compare_digest(hashlib.sha256(connection.getpeercert(binary_form=True)).hexdigest(),self.pin):
                    raise ssl.SSLError('Phone certificate pin mismatch')
                connection.sendall((self.token+'\n').encode())
                stream=connection.makefile('rb');hello=self.message(stream)
                if hello.get('kind')!='hello' or not isinstance(hello.get('token'),str) or not hmac.compare_digest(hello['token'],self.token):
                    raise ValueError('Wi-Fi authentication failed')
                self.connection=connection
                return stream
            except BaseException:
                if stream is not None:stream.close()
                if connection is not None:connection.close()
                else:raw.close()
                raise
        raise TimeoutError('电脑无法通过 Wi-Fi 连接手机。当前网络可能隔离终端；请改用允许设备互访的局域网，或手机热点。')

    def close(self):
        if self.connection is not None:
            try:self.connection.shutdown(socket.SHUT_RDWR)
            except OSError:pass
            self.connection.close();self.connection=None


class WifiPhoneReader(PhoneReader):
    transport='Wi-Fi'
    app_mode=False

    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.session=None

    def launch(self,phone,host):
        if self.app_mode:
            config=base64.b64encode(json.dumps(dict(phone=phone,host=host,port=str(self.session.port),
                keys=self.session.phone_keys,token=self.session.token)).encode()).decode()
            result=self.command('shell','am','start','-n','org.chipdesign.sensorstream/.MainActivity',
                '--es','config',config).stdout
            if 'Error' in result:raise RuntimeError('无法打开六轴采集 App；请检查是否已安装批准的版本')
            return ''
        args=['app_process','/system/bin',CLASS,'--wifi-listen',phone,str(self.session.port),
              host,self.session.phone_keys,self.session.token]
        # All values are generated/validated locally and shell quoted. This
        # experimental shell mode does not guarantee survival after USB removal.
        launch=('CLASSPATH='+shlex.quote(self.remote)+' /system/bin/setsid /system/bin/nohup '+
                ' '.join(shlex.quote(a) for a in args)+' >/dev/null 2>&1 </dev/null & echo $!')
        return self.command('shell',launch).stdout.strip()

    def _read(self):
        stream=None
        try:
            self.emit(dict(kind='status',source='phone',ready=False,
                message='Wi-Fi 模式：先经 USB 启动临时采集器，请保持手机和电脑在同一局域网…'))
            self.prepare()
            if self.stop_event.is_set():return
            output=self.command('shell','ip','-4','addr','show').stdout
            phone,host=phone_route(output)
            self.session=TlsSession(host,phone)
            if self.stop_event.is_set():return
            try:result=self.launch(phone,host)
            except subprocess.SubprocessError:
                # Command arguments contain ephemeral credentials: never log them.
                raise RuntimeError('USB 启动 Wi-Fi 采集器失败，请重新连接 USB') from None
            self.session.phone_keys=''
            if result.isdigit() and int(result)>1:self.pid=int(result)
            self.emit(dict(kind='status',source='phone',ready=False,
                message=('请在手机“六轴只读采集”页面点“开始本次采集并返回”，然后可以继续使用手机…'
                         if self.app_mode else '等待加密 Wi-Fi 连接；免安装模式在本机拔线会退出，请保留 USB…')))
            stream=self.session.connect(self.stop_event,timeout=90 if self.app_mode else 12)
            while not self.stop_event.is_set():
                self.handle(self.session.message(stream),self.transport)
        except Exception as exc:
            self.log('wifi_reader_error',reason=str(exc))
            if not self.stop_event.is_set():
                self.emit(dict(kind='error',message=str(exc)))
        finally:
            if self.session is not None:self.session.close()
            if stream is not None:stream.close()
            self._cleanup()
            self.log('wifi_reader_stopped',reset_count=self.reset_count,raw_counts=self.raw_counts)

    def close(self):
        self.stop_event.set()
        # Closing the socket revokes the stream even with USB unplugged. The
        # phone exits on failed output or its independent 15-second watchdog.
        if self.session is not None:
            connection=self.session.connection
            if connection is not None:
                try:connection.shutdown(socket.SHUT_RDWR)
                except OSError:pass
        super().close()


class WifiAppPhoneReader(WifiPhoneReader):
    """An explicitly installed, user-started foreground service, independent of ADB.

    This class never installs APKs or changes phone settings. Each session is
    provisioned over USB; starting collection remains a user action on the phone.
    """
    transport='Wi-Fi App'
    app_mode=True

    def prepare(self):
        self.device=self.usb_device()
        self.app_manifest=json.loads((tool_assets()/'android/sensor-stream-app.json').read_text())
        if not self.command('shell','pm','path','org.chipdesign.sensorstream').stdout.startswith('package:'):
            raise RuntimeError('六轴采集 App 尚未安装；需要用户先批准安装，程序不会自动安装。')

    def handle(self,event,transport='Wi-Fi App'):
        if event.get('kind')=='ready' and event.get('source_sha256')!=self.app_manifest['source_sha256']:
            raise ValueError('采集 App 源码版本不匹配，请使用随此电脑程序提供的 APK')
        super().handle(event,transport)
