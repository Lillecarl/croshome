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
in
{
  # Android's external camera HAL takes only cameras that give finished
  # pictures; the FP4's sensors give raw Bayer frames. A loopback device
  # that PipeWire feeds is the camera Waydroid sees. Waydroid binds every
  # /dev/video* node into the container when it starts.
  boot.extraModulePackages = [ loopback ];
  boot.kernelModules = [ "v4l2loopback" ];
  # exclusive_caps: the node says it captures only while the feeder holds
  # its output, so a reader never opens an empty one.
  boot.extraModprobeConfig = ''
    options v4l2loopback devices=1 video_nr=${toString device} card_label="Waydroid Camera" exclusive_caps=1
  '';

  systemd.user.services.waydroid-camera = {
    description = "Feed the back camera to Waydroid's loopback camera while Android reads it";
    wantedBy = [ "graphical-session.target" ];
    partOf = [ "graphical-session.target" ];
    after = [
      "pipewire.service"
      "wireplumber.service"
    ];
    unitConfig.ConditionUser = config.services.domicile-greeter.username;
    path = [ pkgs.gst_all_1.gstreamer ];
    environment.GST_PLUGIN_SYSTEM_PATH_1_0 = lib.makeSearchPathOutput "lib" "lib/gstreamer-1.0" gstPlugins;
    serviceConfig = {
      ExecStart = "${lib.getExe feeder} --device /dev/video${toString device} --camera ${camera}";
      Restart = "always";
      RestartSec = 2;
    };
  };

  # The camera HAL looks at the node when Android boots, which the session
  # starts.
  systemd.user.services.waydroid-session = {
    wants = [ "waydroid-camera.service" ];
    after = [ "waydroid-camera.service" ];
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
}
