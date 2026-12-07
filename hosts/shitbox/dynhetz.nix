# dynhetz as substituter and builder, through its pynixd listener
# (../dynhetz/pynixd.nix): port 2234, pynixd's own host key, and this
# machine's SSH host key as an admin client, user `shitbox`. What reaches
# dynhetz stays: its GC uploads a path to R2 before it deletes it.
#
# The domicile fork's runner builds never go there: they require the
# domicile-build-runner feature, which only this machine has.
let
  host = "dynhetz-pynixd";
in
{
  # nix-daemon runs ssh as root, which reads the system config.
  programs.ssh = {
    extraConfig = ''
      Host ${host}
        HostName dynhetz.ch.se.eu.org
        Port 2234
        User shitbox
        IdentityFile /etc/ssh/ssh_host_ed25519_key
    '';
    knownHosts.${host} = {
      hostNames = [ "[dynhetz.ch.se.eu.org]:2234" ];
      publicKey = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAtGLJv5RjzUuOGWnsaTREsnAj6xVppAnegaXWfkJHHl";
    };
  };

  nix = {
    distributedBuilds = true;
    buildMachines = [
      {
        hostName = host;
        protocol = "ssh-ng";
        systems = [
          "x86_64-linux"
          "aarch64-linux"
        ];
        maxJobs = 8;
        supportedFeatures = [
          "nixos-test"
          "benchmark"
          "big-parallel"
          "kvm"
        ];
      }
    ];
    settings = {
      # After cache.nixos.org (40): dynhetz answers what nobody else has, such
      # as cross builds. `trusted`: what this machine pushed there is unsigned.
      substituters = [ "ssh-ng://${host}?trusted=1&priority=50" ];
      builders-use-substitutes = true;
    };
  };
}
