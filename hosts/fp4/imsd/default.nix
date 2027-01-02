# VoLTE in userspace: imsd registers to the network's IMS core over the
# `ims` PDN and carries call audio through PipeWire. The modem's own IMS
# client stays idle, as nothing serves its QMI IMS Data requests.
{
  config,
  lib,
  pkgs,
  ...
}:
let
  imsd = pkgs.imsd;
  # The rmnet netdevs ModemManager muxes the PDNs onto.
  ims = "qmapmux+";
  # imsd's protected client and server ports (imsd::util::PortUc/PortUs),
  # fixed in its source.
  protectedPorts = {
    from = 45061;
    to = 45062;
  };
  # RTP_PORT, imsd's default. A call that waits behind another takes
  # RTP_PORT + 2 (imsd-call-waiting.patch).
  rtpPort = 50004;
in
{
  config = lib.mkMerge [
    {
      nixpkgs.overlays = [
        (final: _prev: {
          crafter-build = final.callPackage ./crafter-build.nix { };
          imsd = final.callPackage ./imsd.nix { };
        })
      ];
    }
    (lib.mkIf (config.croshome.volte.ims == "imsd") {
      systemd.packages = [ imsd ];
      systemd.services.imsd = {
        wantedBy = [ "multi-user.target" ];
        # A restarted ModemManager disconnects the ims PDN, and imsd then
        # still reports itself registered (measured 2026-12-31); its unit
        # only Wants ModemManager.
        partOf = [ "ModemManager.service" ];
      };
      services.dbus.packages = [ imsd ];
      # The polkit actions for net.catcrafts.IMS1: the seat's session may call.
      environment.systemPackages = [ imsd ];

      # ims-pdn-up.sh opens these in an nftables `inet filter` table only;
      # this phone filters with iptables. ESP passes INPUT before
      # decapsulation, the SIP inside it after. Inserted, not appended:
      # extraCommands run after the chain's final refuse.
      networking.firewall.interfaces.${ims} = {
        allowedTCPPortRanges = [ protectedPorts ];
        allowedUDPPortRanges = [ protectedPorts ];
        allowedUDPPorts = [
          rtpPort
          (rtpPort + 2)
        ];
      };
      networking.firewall.extraCommands = ''
        ip6tables -I nixos-fw -i ${ims} -p esp -j nixos-fw-accept
      '';
    })
  ];
}
