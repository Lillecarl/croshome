# dynhetz as substituter and builder: its sshd over WireGuard, as lillecarl,
# whom dynhetz's daemon trusts. What reaches dynhetz stays: its GC uploads a
# path to R2 before it deletes it.
#
# The domicile fork's runner builds never go there: they require the
# domicile-build-runner feature, which only this machine has.
let
  host = "dynhetz-nix";
in
{
  # nix-daemon runs ssh as root, which reads the system config.
  programs.ssh = {
    extraConfig = ''
      Host ${host}
        HostName 10.100.0.1
        User lillecarl
        IdentityFile /home/lillecarl/.ssh/id_ed25519
    '';
    knownHosts.${host} = {
      hostNames = [ "10.100.0.1" ];
      publicKey = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIBLqbOegjdwBDGBsxvt+eOjVPFVZShh2R3F8FHa3Ibmd";
    };
  };

  # binfmt still runs aarch64 binaries, but Nix no longer claims the platform:
  # it built aarch64 under QEMU whenever dynhetz's slots were full, the FP4
  # kernel among them, hours each.
  boot.binfmt.addEmulatedSystemsToNixSandbox = false;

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
