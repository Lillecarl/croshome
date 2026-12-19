# shitbox's end of the backbone: eBGP to hetztop over ./wireguard.nix's
# tunnel (../../modules/nixos/backbone.nix). ../dynhetz/backbone.nix has the
# address plan.
{
  croshome.backbone = {
    enable = true;
    asn = 4200000003;
    routerId = "10.44.0.3";
    loopback = "10.44.0.3";
    peers.hetztop = {
      interface = "wg-hetztop";
      address = "10.44.33.1";
      asn = 4200000002;
      accept = [
        "10.44.0.1/32"
        "10.44.0.2/32"
        "10.44.0.4/32"
        "10.44.0.5/32"
      ];
    };
  };
}
