#!/usr/bin/env bash
set -euo pipefail
umask 077
[[ $EUID -ne 0 ]] || { echo "Run as normal OpenSurround user"; exit 1; }
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
host="${1:-}"
python3 - "$host" <<'PY'
import ipaddress,sys,subprocess,json
ip=ipaddress.IPv4Address(sys.argv[1])
if not any(ip in ipaddress.IPv4Network(n) for n in ("10.0.0.0/8","172.16.0.0/12","192.168.0.0/16")):
    raise SystemExit("Supply private management LAN IPv4")
if str(ip).startswith("10.77.0."):
    raise SystemExit("Do not expose terminal on the reference audio AP")
if not any(a.get("local")==str(ip) for i in json.loads(subprocess.check_output(["ip","-j","-4","addr"])) for a in i.get("addr_info",[])):
    raise SystemExit("Address not assigned locally")
PY
dir="$HOME/.config/opensurround/terminal"
unit="$HOME/.config/systemd/user/opensurround-terminal.service"
for p in "$dir" "$unit" "$root"; do
    [[ "$p" =~ ^/[a-zA-Z0-9_./-]+$ ]] || exit 1
done
[[ ! -e "$dir" && ! -e "$unit" ]] || { echo "Terminal already configured; preserve existing certificates."; exit 1; }
sudo apt-get install -y ttyd openssl curl
help="$(ttyd --help 2>&1 || true)"
for opt in --ssl-ca --check-origin --once --writable --index; do
    grep -q -- "$opt" <<<"$help" || { echo "Installed ttyd lacks $opt"; exit 1; }
done
mkdir -p "$(dirname "$dir")" "$(dirname "$unit")"
tmp="$(mktemp -d)"
pid=""
trap 'if [[ -n "$pid" ]]; then kill "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true; fi; rm -rf "$tmp"' EXIT
# Obtain the packaged frontend over a private Unix socket, never expose an unauthenticated shell.
ttyd -i "$tmp/frontend.sock" /usr/bin/false >"$tmp/ttyd.log" 2>&1 &
pid=$!
for i in {1..50}; do
    [[ -S "$tmp/frontend.sock" ]] && break
    kill -0 "$pid" || { cat "$tmp/ttyd.log"; exit 1; }
    sleep .1
done
curl --fail --silent --show-error --unix-socket "$tmp/frontend.sock" http://localhost/ > "$tmp/original.html"
kill "$pid"; wait "$pid" || true; pid=""
python3 "$root/tools/terminal_keys.py" "$tmp/original.html" "$tmp/index.html"
openssl req -x509 -newkey rsa:3072 -nodes -days 365 -subj '/CN=OpenSurround Terminal CA' -addext 'basicConstraints=critical,CA:TRUE' -keyout "$tmp/ca.key" -out "$tmp/ca.crt"
openssl req -new -newkey rsa:2048 -nodes -subj '/CN=OpenSurround Terminal' -keyout "$tmp/server.key" -out "$tmp/server.csr"
printf 'subjectAltName=IP:%s\nextendedKeyUsage=serverAuth\nbasicConstraints=CA:FALSE\n' "$host" > "$tmp/server.ext"
openssl x509 -req -in "$tmp/server.csr" -CA "$tmp/ca.crt" -CAkey "$tmp/ca.key" -CAcreateserial -days 365 -extfile "$tmp/server.ext" -out "$tmp/server.crt"
openssl req -new -newkey rsa:2048 -nodes -subj '/CN=OpenSurround Maintenance Client' -keyout "$tmp/client.key" -out "$tmp/client.csr"
printf 'extendedKeyUsage=clientAuth\nbasicConstraints=CA:FALSE\n' > "$tmp/client.ext"
openssl x509 -req -in "$tmp/client.csr" -CA "$tmp/ca.crt" -CAkey "$tmp/ca.key" -CAserial "$tmp/ca.srl" -days 365 -extfile "$tmp/client.ext" -out "$tmp/client.crt"
echo "Choose an export password for the browser client certificate:"
openssl pkcs12 -export -inkey "$tmp/client.key" -in "$tmp/client.crt" -certfile "$tmp/ca.crt" -out "$tmp/client.p12"
mkdir -m 700 "$dir"
for file in ca.crt server.crt server.key client.p12 index.html; do install -m 600 "$tmp/$file" "$dir/$file"; done
cat > "$unit" <<EOF
[Unit]
Description=OpenSurround on-demand maintenance terminal

[Service]
Type=simple
ExecStart=/usr/bin/ttyd --interface $host --port 7681 --ssl --ssl-cert $dir/server.crt --ssl-key $dir/server.key --ssl-ca $dir/ca.crt --check-origin --max-clients 1 --once --writable --index $dir/index.html /bin/bash -l
WorkingDirectory=$root
RuntimeMaxSec=1800
KillMode=control-group
Restart=no
UMask=0077
EOF
systemctl --user daemon-reload
echo "Installed but NOT started. Import $dir/ca.crt as trusted CA and $dir/client.p12 as client identity using a secure file transfer."
echo "Start: systemctl --user start opensurround-terminal.service"
echo "Stop:  systemctl --user stop opensurround-terminal.service"
echo "URL: https://$host:7681/ (client certificate required; never bypass certificate warnings)"
echo "One connection, maximum service lifetime 30 minutes. No automatic startup."
