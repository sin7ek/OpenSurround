# Dedicated network access (reference platform)

The policy is opt-in. It keeps the NetworkManager AP and Ethernet profile unchanged.
It requires the reference interfaces wlp2s0 (OpenSurround AP, 10.77.0.1/24) and enp3s0 (management/uplink). The audio and OTA ports are 8927 and 8938. It does not modify the global nftables configuration or enable the distribution's nftables service.

## Install

Stop audio/diagnostic tests first. Connect over Ethernet management, not the audio SSID.
Install nftables if absent (sudo apt install nftables). Run as the normal OpenSurround user:

    bash tools/install_network_policy.sh <approved-mac-1> <approved-mac-2> ...

Provide the actual current per-SSID MAC addresses, not necessarily factory MAC addresses. The initial local registry is saved in /etc/opensurround/network.json, root-owned. Reinstallation preserves that registry. Use stable per-SSID MAC addresses on Android. The installer copies a fixed helper to /usr/local/sbin/ows-network-policy, checks a dedicated sudoers file with visudo, checks nftables syntax before applying, and enables a systemd boot unit. No sudo access to arbitrary nft commands or writable scripts is added.

Restart the dashboard user service after updating the repository. Network access shows policy status, approved MACs, association/authorization indications and timed discovery, approval/revocation and Internet controls. Changes are disabled while the audio port is listening or a dashboard test is running. Discovery permits DHCP to unknown MACs for 120 seconds; it does not permit audio or OTA. A new endpoint also needs a configured client ID and routing in the local TOML configuration. Changing MAC approval does not change its channel routing. Applying a policy change closes discovery.

The existing AP may still report stations which are trying to associate. The filter blocks IP input/forwarding, not 802.11 association, ARP or direct station-to-station traffic. MAC addresses and legacy plaintext client IDs are spoofable; this is not cryptographic device authentication. Keep WPA2 enabled and do not expose the HTTP dashboard to untrusted networks. When all endpoints have explicit distinct IDs, strict admission defaults on and auto-discovery of clients is disabled. The reference audio server rejects peers outside 10.77.0.0/24; nftables separately requires the AP ingress interface for audio/OTA. Optional Internet allows public IPv4 forwarding via enp3s0 subject to existing routing/firewalls, with common private, link-local, CGNAT and multicast destinations excluded. IPv6 forwarding is denied. DNS/DHCP are still available to approved stations. The policy does not provide complete isolation against a hostile client with a spoofed approved identity.

## Verify

    sudo -n /usr/local/sbin/ows-network-policy status
    sudo nft list table inet ows_access
    systemctl status ows-network-policy.service

Run the 5.1.2 test, verify all configured endpoints connect, and check the dashboard still works over Ethernet. Verify unregistered MAC and non-AP audio attempts are denied using an owned test device. Check reboot persistence only after these tests. Kernel messages with OWS denied prefixes are rate-limited; they are not yet shown as a dashboard event stream.

## Rollback

Over Ethernet:

    sudo systemctl disable --now ows-network-policy.service
    sudo /usr/local/sbin/ows-network-policy disable

This deletes only the inet ows_access table and leaves the original AP configuration unchanged. Remove the optional sudoers file with sudo if retiring the helper. To reinstall or update the privileged helper, rerun the installer from a reviewed checkout. Do not copy a modified user-writable helper into a root execution path without reviewing it. The strict client ID setting may be explicitly disabled with strict_client_ids = false in the local [server] section for development; do not do so on an untrusted network.

No firewall kernel or hardware integration test is implied by unit tests of generated rules. Test on the reference NUC before deploying elsewhere.
