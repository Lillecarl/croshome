{ lib, ... }:
{
  imports = [
    ./81voltd.nix
    ./imsd
  ];

  options.croshome.volte.ims = lib.mkOption {
    type = lib.types.nullOr (
      lib.types.enum [
        "81voltd"
        "imsd"
      ]
    );
    default = null;
    description = ''
      The IMS client that carries VoLTE calls. One at most: two IMS stacks
      on one ims PDN flap it.

      - `81voltd`: the modem's own IMS client, whose bearer requests over
        the QMI IMS Data service 81voltd answers through ModemManager.
        Call audio stays in the ADSP.
      - `imsd`: a userspace IMS client over the ims PDN, with call audio
        through PipeWire. The modem's client stays idle.
      - `null`: no VoLTE.
    '';
  };
}
