# Echo cancel and noise suppression for the mic, running only while
# something records (croshome#79). Design: ./mic-cleaning-design.md.
{ pkgs, ... }:
let
  # Also named in ./wireplumber-mic-cleaning.conf.
  source = "mic-clean.source";
  reference = "mic-clean.reference";
in
{
  services.pipewire.extraConfig.pipewire."60-mic-cleaning"."context.modules" = [
    {
      name = "libpipewire-module-echo-cancel";
      # A missing module must not take the audio daemon down.
      flags = [ "nofail" ];
      args = {
        "monitor.mode" = true;
        # The mic's own quantum; the module then runs 960-frame webrtc blocks
        # (module-echo-cancel.c:1580-1592), all of them each cycle with
        # ./patches/pipewire-echo-cancel-every-block.patch. Without the patch,
        # 1024 cut 20 ms of mic and reference every 320 ms (T5: 3-24 dB).
        # webrtc's own 480/48000 rounds to a quantum of 256: dropouts.
        # AEC3 (the default) beats webrtc.mobile_mode here: mobile mode
        # settled at 8 dB on T5, AEC3 at a median of 20 dB.
        "node.latency" = "1024/48000";
        "audio.channels" = 1;
        "audio.position" = [ "MONO" ];
        "capture.props"."node.name" = "mic-clean.capture";
        "source.props" = {
          "node.name" = source;
          "filter.smart" = true;
          "filter.smart.name" = "mic-clean";
          # The WirePlumber script enables it while something records.
          "filter.smart.disabled" = true;
        };
        "sink.props" = {
          "node.name" = reference;
          "node.autoconnect" = false;
        };
      };
    }
  ];

  services.pipewire.wireplumber.extraScripts."mic-cleaning/echo-cancel-reference.lua" =
    builtins.readFile ./echo-cancel-reference.lua;

  services.pipewire.wireplumber.configPackages = [
    (pkgs.writeTextDir "share/wireplumber/wireplumber.conf.d/60-mic-cleaning.conf" (
      builtins.readFile ./wireplumber-mic-cleaning.conf
    ))
  ];
}
