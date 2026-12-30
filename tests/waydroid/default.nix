/*
  Waydroid in a guest: Android on software rendering, its windows in a
  headless sway. sway speaks text-input-v3 and input-method-v2.

  Our hwcomposer and keyboard report Android's text fields to sway.
  `input_method.py` is the host's keyboard there.

  No render node, so Waydroid takes swiftshader and its default gralloc.
*/
{ mkTest, waydroid }:
mkTest {
  name = "waydroid";
  backend = "qemu";
  pythonPath = [ ./lib ];
  phases.text-input = {
    script = ../waydroid.py;
    after = [ "boot" ];
  };
  nodes.phone =
    {
      pkgs,
      lib,
      ...
    }:
    let
      python = pkgs.python3.withPackages (p: [ p.pywayland ]);
      # The input method speaks a protocol that wayland-protocols lacks.
      protocol =
        pkgs.runCommand "input-method-protocol"
          {
            nativeBuildInputs = [
              pkgs.pkg-config
              pkgs.python3Packages.pywayland
            ];
            buildInputs = [
              pkgs.wayland-protocols
              pkgs.wayland-scanner
            ];
          }
          ''
            mkdir -p $out/input_method_protocol
            pywayland-scanner --output-dir $out/input_method_protocol --input \
              ${pkgs.wayland-scanner}/share/wayland/wayland.xml \
              ${pkgs.wayland-protocols}/share/wayland-protocols/unstable/text-input/text-input-unstable-v3.xml \
              ${pkgs.wlroots.src}/protocol/input-method-unstable-v2.xml
          '';
    in
    {
      imports = [ (import ./android.nix { inherit waydroid; }) ];
      environment.systemPackages = [
        pkgs.grim
        python
      ];

      users.users.alice.linger = true;

      systemd.user.services.sway = {
        wantedBy = [ "default.target" ];
        environment = {
          WLR_BACKENDS = "headless";
          WLR_LIBINPUT_NO_DEVICES = "1";
          WLR_RENDERER = "pixman";
        };
        serviceConfig.ExecStart = "${lib.getExe pkgs.sway} --config ${pkgs.writeText "sway.conf" ''
          output HEADLESS-1 resolution 540x1170
          default_border none
          xwayland disable
        ''}";
      };
      systemd.user.services.input-method = {
        environment = {
          WAYLAND_DISPLAY = "wayland-1";
          PYTHONPATH = protocol;
        };
        serviceConfig.ExecStart = "${lib.getExe python} ${./input_method.py} %t/fields.jsonl %t/edits";
      };
    };
}
