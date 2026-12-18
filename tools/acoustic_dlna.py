"""Local UPnP renderer discovery. Never changes renderer volume."""
import http.client
import json
import subprocess
import ipaddress
import socket
import time
import xml.etree.ElementTree as ET
from urllib.parse import urlsplit, urljoin
from xml.sax.saxutils import escape

TARGET = "urn:schemas-upnp-org:device:MediaRenderer:1"


def endpoint(url, peer):
    u = urlsplit(url)
    if (u.scheme != "http" or u.hostname != peer or u.username or u.password
            or u.fragment or not u.hostname):
        raise ValueError("Renderer URL must use the discovered peer's IPv4 address")
    ip = ipaddress.IPv4Address(peer)
    if not ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_unspecified:
        raise ValueError("Renderer must be on a private IPv4 network")
    return u


def request(url, peer, method="GET", body=None, headers=None):
    u = endpoint(url, peer)
    conn = http.client.HTTPConnection(peer, u.port or 80, timeout=2)
    try:
        conn.request(method, (u.path or "/") + ("?" + u.query if u.query else ""),
                     body=body, headers=headers or {})
        response = conn.getresponse()
        data = response.read(262145)
        if response.status != 200 or len(data)>262144:
            raise OSError("Renderer HTTP response rejected: "+str(response.status))
        return data
    finally:
        conn.close()


def parse_description(raw, location, peer):
    root = ET.fromstring(raw)
    for dev in root.findall(".//{*}device"):
        typ = dev.findtext("{*}deviceType", "")
        if ":device:MediaRenderer:" not in typ:
            continue
        for service in dev.findall("./{*}serviceList/{*}service"):
            st = service.findtext("{*}serviceType", "")
            if not st.startswith("urn:schemas-upnp-org:service:AVTransport:"):
                continue
            url = urljoin(location, service.findtext("{*}controlURL", ""))
            endpoint(url, peer)
            return {"name":dev.findtext("{*}friendlyName",peer)[:120],
                    "model":dev.findtext("{*}modelName","")[:120],
                    "udn":dev.findtext("{*}UDN","")[:180],
                    "peer":peer,"control":url,"service":st}
    return None


def discover(interface_ip, seconds=3):
    ip = ipaddress.IPv4Address(interface_ip)
    if ip.is_loopback or ip.is_unspecified:
        raise ValueError("Select a local LAN IPv4 address")
    locations = {}
    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
        sock.bind((str(ip),0))
        sock.setsockopt(socket.IPPROTO_IP,socket.IP_MULTICAST_IF,ip.packed)
        msg = ("M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\n"
               'MAN: "ssdp:discover"\r\nMX: 2\r\nST: '+TARGET+"\r\n\r\n")
        sock.sendto(msg.encode(),("239.255.255.250",1900))
        end = time.monotonic()+seconds
        while time.monotonic()<end and len(locations)<16:
            sock.settimeout(max(.01,end-time.monotonic()))
            try:
                raw, addr = sock.recvfrom(8192)
            except socket.timeout:
                break
            headers = dict((k.strip().lower(),v.strip()) for k,v in
                           (line.split(":",1) for line in raw.decode("latin1").splitlines() if ":" in line))
            url = headers.get("location","")
            try:
                endpoint(url,addr[0])
            except ValueError:
                continue
            locations[url]=addr[0]
    devices = []
    for location,peer in locations.items():
        try:
            d = parse_description(request(location,peer),location,peer)
            if d and d not in devices:
                devices.append(d)
        except (ValueError,OSError,ET.ParseError,http.client.HTTPException):
            continue
    return devices


def action(device, name, **args):
    service = device["service"]
    payload = "".join("<"+k+">"+escape(str(v))+"</"+k+">" for k,v in args.items())
    body = ('<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body><u:'+name+
            ' xmlns:u="'+escape(service)+'"><InstanceID>0</InstanceID>'+payload+
            '</u:'+name+'></s:Body></s:Envelope>').encode()
    return request(device["control"],device["peer"],"POST",body,
                   {"Content-Type":"text/xml; charset=utf-8","SOAPACTION":'"'+service+'#'+name+'"'})


def play(device, url):
    action(device,"SetAVTransportURI",CurrentURI=url,CurrentURIMetaData="")
    action(device,"Play",Speed="1")


def stop(device):
    action(device,"Stop")


def interfaces():
    """Enumerate active private IPv4 addresses using Debian's iproute2."""
    rows = json.loads(subprocess.check_output(
        ["ip","-j","-4","addr","show","up"], text=True, timeout=3))
    result = []
    networks = [ipaddress.ip_network(n) for n in
                ("10.0.0.0/8","172.16.0.0/12","192.168.0.0/16")]
    for row in rows:
        for addr in row.get("addr_info", []):
            if addr.get("family") != "inet" or addr.get("scope") != "global":
                continue
            ip = ipaddress.IPv4Address(addr["local"])
            if any(ip in net for net in networks):
                result.append({"interface":row["ifname"],"ip":str(ip)})
    return result
