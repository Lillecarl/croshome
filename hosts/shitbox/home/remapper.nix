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
        libvirt = {
          domain = "win11-4";
          vmUsb = [
            # 8BitDo: the product id changes with the controller's mode.
            {
              vendor = "2dc8";
              product = "301c";
            }
            {
              vendor = "2dc8";
              product = "310a";
            }
            {
              vendor = "2dc8";
              product = "310c";
            }
            # Glorious Model D: QEMU's emulated USB mouse is polled every 8 ms,
            # passthrough keeps its own 1000 Hz.
            {
              vendor = "258a";
              product = "0033";
            }
          ];
          # The K1301FN keyboard reaches the VM through an evdev input and an
          # emulated USB keyboard (8 ms polling), not USB passthrough: it never
          # leaves the host, so the desktop gets it back at once. Every node of it.
          forward = [
            {
              vendor = "1c4f";
              product = "0083";
            }
          ];
          usbHid = [ "keyboard" ];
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
