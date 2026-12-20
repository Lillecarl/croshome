{ lib, pkgs, ... }:

{
  # The device's UCM plus the Voice Call verb, which needs the q6voice
  # kernel patches in ./kernel.nix. Same paths as the device's package,
  # so this one wins by priority.
  environment.systemPackages = [
    (lib.hiPrio (
      pkgs.runCommand "fairphone-fp4-ucm-voice-call" { } ''
        mkdir -p $out/share/alsa/ucm2/Fairphone/fp4
        cp ${./ucm/fp4.conf} $out/share/alsa/ucm2/Fairphone/fp4/fp4.conf
        cp ${./ucm/VoiceCall.conf} $out/share/alsa/ucm2/Fairphone/fp4/VoiceCall.conf
      ''
    ))
  ];
}
