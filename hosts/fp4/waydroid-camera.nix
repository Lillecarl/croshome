{
  config,
  lib,
  pkgs,
  ...
}:

let
  device = 42;
  # The main back camera, as PipeWire names its node.
  camera = "libcamera_input._base_soc_0_cci_ac4a000_i2c-bus_0_camera_1a";

  gstPlugins = [
    pkgs.gst_all_1.gstreamer
    pkgs.gst_all_1.gst-plugins-base
    # jpegenc, multipartmux
    pkgs.gst_all_1.gst-plugins-good
    # pipewiresrc
    config.services.pipewire.package
  ];

  # nixpkgs' module needs the kernel's dev output, which this kernel lacks.
  loopback = pkgs.callPackage ./pkgs/v4l2loopback.nix {
    inherit (config.boot.kernelPackages) kernel v4l2loopback;
  };

  feeder = pkgs.writers.writePython3Bin "waydroid-camera" {
    # ruff formats it; these flake8 rules disagree with ruff's style.
    flakeIgnore = [
      "E203"
      "E501"
      "W503"
    ];
  } (builtins.readFile ./waydroid-camera.py);

  overlay = "/var/lib/waydroid/overlay/vendor/etc/permissions/waydroid-camera.xml";

  back = pkgs.writers.writePython3Bin "waydroid-camera-back" {
    flakeIgnore = [
      "E203"
      "E501"
      "W503"
    ];
  } (builtins.readFile ./waydroid-camera-back.py);
in
{
  # Android's external camera HAL takes only cameras that give finished
  # pictures; the FP4's sensors give raw Bayer frames. A loopback device
  # that PipeWire feeds is the camera Waydroid sees. Waydroid binds every
  # /dev/video* node into the container when it starts.
  boot.extraModulePackages = [ loopback ];
  boot.kernelModules = [ "v4l2loopback" ];
  # exclusive_caps: the node says it captures only while the feeder holds
  # its output, so a reader never opens an empty one. max_buffers: the HAL
  # asks for 4 ("VIDIOC_REQBUFS expected 4 buffers, got 2").
  boot.extraModprobeConfig = ''
    options v4l2loopback devices=1 video_nr=${toString device} card_label="Waydroid Camera" exclusive_caps=1 max_buffers=8
  '';

  # Android's camera group: the external camera provider runs in it. Not
  # the seat user's, so pages cannot open the loopback: the engine reads
  # V4L2 nodes directly when its PipeWire camera list is gone.
  users.groups.waydroid-camera.gid = 1006;
  # Before 73-seat-late.rules, which grants the seat user uaccess nodes.
  services.udev.packages = [
    (pkgs.writeTextDir "lib/udev/rules.d/72-waydroid-camera.rules" ''
      SUBSYSTEM=="video4linux", ATTR{name}=="Waydroid Camera", GROUP="waydroid-camera", MODE="0660", TAG-="uaccess"
    '')
  ];

  # A system unit as the seat user, for the group the session lacks; it
  # reaches the user's PipeWire, needed only when a reader streams.
  systemd.services.waydroid-camera = {
    description = "Feed the back camera to Waydroid's loopback camera while Android reads it";
    wantedBy = [ "multi-user.target" ];
    # The camera HAL looks at the node when Android boots.
    before = [ "waydroid-container.service" ];
    path = [ pkgs.gst_all_1.gstreamer ];
    environment.GST_PLUGIN_SYSTEM_PATH_1_0 = lib.makeSearchPathOutput "lib" "lib/gstreamer-1.0" gstPlugins;
    serviceConfig = {
      ExecStart = "${lib.getExe feeder} --device /dev/video${toString device} --camera ${camera}";
      User = config.services.domicile-greeter.username;
      SupplementaryGroups = [ "waydroid-camera" ];
      Restart = "always";
      RestartSec = 2;
    };
  };

  # Waydroid's overlay lays this over the image's /vendor. A copy, not a
  # link: the container cannot see /nix/store.
  systemd.services.waydroid-camera-features = {
    description = "Tell Android its only camera is the external one";
    before = [ "waydroid-container.service" ];
    requiredBy = [ "waydroid-container.service" ];
    serviceConfig.Type = "oneshot";
    script = ''
      install -Dm644 ${./waydroid-camera-features.xml} ${overlay}
    '';
  };

  # The HAL reports its camera as external; apps like BankID open only a
  # back camera. Wanted, not required: a vendor image it was not written for
  # keeps the stock library, and Waydroid still starts.
  systemd.services.waydroid-camera-back = {
    description = "Make Waydroid's external camera a back camera";
    before = [ "waydroid-container.service" ];
    wantedBy = [ "waydroid-container.service" ];
    path = [ pkgs.e2fsprogs ];
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "${lib.getExe back} --image /var/lib/waydroid/images/vendor.img --overlay /var/lib/waydroid/overlay/vendor";
    };
  };
}
