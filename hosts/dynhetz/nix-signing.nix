{ config, ... }:
let
  dir = "/var/lib/nix-signing";
in
{
  # dynhetz signs every path it builds, so another host imports one with no
  # --no-check-sigs. The key is made here and never leaves this host; the
  # other hosts trust its public half (profiles/nixos/base.nix).
  systemd.services.nix-signing-key = {
    description = "The key dynhetz signs its builds with";
    wantedBy = [ "multi-user.target" ];
    before = [ "pynixd.service" ];
    requiredBy = [ "pynixd.service" ];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
    };
    path = [ config.nix.package ];
    script = ''
      set -euo pipefail
      install -d -m 0755 ${dir}
      cd ${dir}
      if [ ! -f secret.key ]; then
        (umask 077; nix --extra-experimental-features nix-command key generate-secret --key-name dynhetz-1 > secret.key)
      fi
      nix --extra-experimental-features nix-command key convert-secret-to-public < secret.key > public.key
      chmod 644 public.key
    '';
  };

  nix.settings.secret-key-files = [ "${dir}/secret.key" ];
}
