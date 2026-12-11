{
  config,
  lib,
  pkgs,
  modulesPath,
  inputs,
  ...
}:
{
  imports = [
    ../../profiles/nixos/base.nix
    (modulesPath + "/profiles/qemu-guest.nix")
    ./disko.nix
    ./heycarl.nix
    ./music.nix
    ./pynixd.nix
    ./nix-gc.nix
    ./postgres.nix
    ./remote-builder.nix
    ./secrets.nix
    ./stash.nix
    ./wireguard.nix
    ./backbone.nix
  ];
  config = {
    users.users.lillecarl.extraGroups = [
      "wheel"
      "podman"
      "stash"
    ];
    home-manager.users.lillecarl = import ./home.nix;

    boot.loader.grub.enable = true;
    boot.initrd.availableKernelModules = [
      "ahci"
      "xhci_pci"
      "virtio_scsi"
    ];
    networking.hostName = "hetztop";
    networking.firewall.allowedTCPPorts = [
      4321
      8080
    ];
    nix.settings = {
      trusted-public-keys = [
        "hydra.nixos.org-1:CNHJZBh9K4tP3EKF6FkkgeVYsS3ohTl+oS0Qa8bezVs="
        "lillecarl.cachix.org-1:NN/LLMg7mbyvZCu32Qlo8LpSHqNw7Rr3VBCEYQvRpT0="
      ];
    };
    # The front door for everything public on this host: dex, and one
    # oauth2-proxy in front of each app. ../../modules/nixos/gate.nix has the
    # shape, and why it is that shape.
    #
    # Certificates come over DNS-01 with a Cloudflare token scoped to
    # lillecarl.com and to this host's address (CLOUDFLARE_DNS_API_TOKEN in
    # hetztop.yaml), one wildcard for *.lillecarl.com. Browsers still need a
    # record per name, made by hand in Cloudflare for now; no wildcard record,
    # so another machine can take any other name:
    #
    #   dex.lillecarl.com, stash.lillecarl.com, app.lillecarl.com,
    #   hey.lillecarl.com   A 65.108.150.98
    #
    # A record and no AAAA: this host's only global address is 65.108.150.98/32
    # on enp1s0.
    services.gate = {
      enable = true;
      baseDomain = "lillecarl.com";
      acmeEmail = "git@lillecarl.com";
      acme.credentialFiles.CLOUDFLARE_DNS_API_TOKEN_FILE = config.sops.secrets.CLOUDFLARE_DNS_API_TOKEN.path;
      cookieSecretFile = config.sops.secrets.gate-cookie-secret.path;
      idp = {
        # The login dex checks, not a mailbox: nothing is ever sent to it.
        email = "git@lillecarl.com";
        username = "lillecarl";
        passwordHashFile = config.sops.secrets.dex-password-hash.path;
      };
      apps.app = {
        # Nothing serves this yet. A static 200 is what an authenticated
        # request gets, which is exactly enough to prove that the login works
        # before the webapp exists; point it at the app's loopback address --
        # `http://127.0.0.1:3000` -- when there is one.
        upstream = "static://200";
        clientSecretFile = config.sops.secrets.dex-client-app.path;
      };
    };

    # base gives every host Ollama; this CPU-only app server has no model
    # pulled and no use for one.
    services.ollama.enable = lib.mkForce false;

    programs.ai-rebuild = {
      enable = true;
      sudo.users = [ "lillecarl" ];
    };
    services.btrfs-housekeeping = {
      enable = true;
      sudoUsers = [ "lillecarl" ];
    };
    system.stateVersion = "25.11";
  };
}
