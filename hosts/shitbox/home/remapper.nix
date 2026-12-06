# The wireless numpad (MOSART dongle) drives the gaming VM: input routing,
# the controller's USB passthrough, the right monitor's input, brightness
# and volume. Ported from ~/Code/nixos scripts/remapper2.py, with the same
# keys. The numpad itself never goes to the VM, so KP2 always comes back.
let
  key = k: "KEY_${k}";
  bind = k: actions: {
    key = key k;
    inherit actions;
  };
  hold = k: actions: bind k actions // { hold = key "KP0"; };
  vcpInput = value: {
    do = "vcp";
    model = "XWU-CBA";
    feature = "0x60";
    inherit value;
  };
  brightness = delta: {
    do = "brightness";
    inherit delta;
  };
in
{
  # Typing goes through it. A weight and not Nice: the user manager's LimitNICE
  # is 0, so a unit with a negative Nice fails to start.
  systemd.user.services.remapper.Service.CPUWeight = 10000;

  services.remapper = {
    enable = true;
    settings = {
      # The dongle has several nodes named alike; only one reports the keypad.
      numpad = {
        vendor = "062a";
        product = "4101";
        keys = [ (key "KP0") ];
      };
      plugins = {
        # The VM is qemuvm-win11.service (hosts/shitbox/vfio.nix).
        qemuvm = {
          unit = "qemuvm-win11.service";
          qmp = "/run/qemuvm-win11/remapper.qmp";
          vmUsb = import ../vm-usb.nix;
          # The K1301FN keyboard reaches the VM through an evdev input and the
          # VM's emulated USB keyboard (8 ms polling), not USB passthrough: it
          # never leaves the host, so the desktop gets it back at once. Every
          # node of it.
          forward = [
            {
              vendor = "1c4f";
              product = "0083";
            }
          ];
          capsAsCtrlEsc = true;
        };
        ddc.brightness = {
          primary = "BenQ XL2430T";
          follower = "XWU-CBA";
          offset = 25;
        };
        audio = { };
      };
      bindings = [
        (bind "KP0" [
          {
            do = "tap";
            key = key "SPACE";
          }
          {
            do = "sound";
            file = "/home/lillecarl/Documents/kbnotification.mp3";
          }
        ])
        (bind "KP1" [ { do = "guest"; } ])
        (bind "KP2" [ { do = "host"; } ])
        (bind "KP4" [ (vcpInput "0x11") ]) # DisplayPort
        (bind "KP5" [ (vcpInput "0x0f") ]) # HDMI
        (bind "KPPLUS" [
          {
            do = "volume";
            up = true;
          }
        ])
        (bind "KPMINUS" [
          {
            do = "volume";
            up = false;
          }
        ])
        (hold "KP1" [ { do = "vm-start"; } ])
        (hold "KP2" [ { do = "vm-stop"; } ])
        (hold "KPPLUS" [ (brightness 10) ])
        (hold "KPMINUS" [ (brightness (-10)) ])
      ];
    };
  };
}
