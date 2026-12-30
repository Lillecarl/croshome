{ config, lib, pkgs, ... }:

let
  defaultUserName = "lillecarl";
in
{
  imports = [
    ./backbone.nix
    ./healthcheck.nix
    ./plugd.nix
    ./touchpad.nix
    ./waydroid-camera.nix
    ./waydroid-nfc.nix
  ];

  # Mobile NixOS evaluates this with its own nixpkgs pin, not croshome's
  # `pkgsFor`: the kernel patches on the fork are tested against that pin.
  # ../../default.nix prepends the common Mobile NixOS configuration.
  config = {
    networking.hostName = lib.mkDefault "fp4";

    system.stateVersion = "26.11";

    # We evaluate and build aarch64-linux closures from a darwin host
    # (builds happen on a remote builder), so allow packages Nixpkgs
    # considers unsupported on the build platform. This replaces
    # exporting NIXPKGS_ALLOW_UNSUPPORTED_SYSTEM=1.
    nixpkgs.config.allowUnsupportedSystem = true;

    # Unfree firmware and packages (also set by the FP4 device port).
    nixpkgs.config.allowUnfree = true;

    # 1.24.2 aborts on every stop while the data and IMS bearers are both
    # connected and multiplexed: cleanup counts them against the
    # non-multiplexed maximum. Each polkit restart stops it (Requires=).
    # Fixed upstream in 0edcb916, first in 1.25.95. Only the service takes
    # the patch: an overlay rebuilds NetworkManager, PipeWire and the rest
    # of what links libmm-glib, which the fix does not touch.
    networking.modemmanager.package = pkgs.modemmanager.overrideAttrs (old: {
      patches = (old.patches or [ ]) ++ [
        ./patches/modemmanager-fix-cleanup-of-multiplexed-bearers.patch
      ];
    });

    # libssc mishandles the GError when a sensor request fails, so
    # iio-sensor-proxy crashed on every ADSP restart. Both bugs are
    # still in upstream main (v0.4.4) as of 2026-10-11. Its sample-rate
    # property is declared a string but holds a float (also in 0.4.4).
    # 0.2.2's open_sync waits for a first report with no timeout: when
    # none came, waydroid-sensord hung and Android boot-looped (#45).
    # 0.4.4 returns once the open finishes.
    nixpkgs.overlays = [
      (final: prev: {
        libssc = prev.libssc.overrideAttrs (old: {
          version = "0.4.4";
          src = final.fetchFromCodeberg {
            owner = "DylanVanAssche";
            repo = "libssc";
            tag = "v0.4.4";
            hash = "sha256-C9A0NtkGztSJQIkv4diGAPhZMUiIUszRNYif2yZL8nI=";
          };
          patches = (old.patches or [ ]) ++ [
            ./patches/libssc-log-the-error-before-handing-it-to-the-task.patch
            ./patches/libssc-return-the-error-when-open-or-close-fails.patch
            ./patches/libssc-declare-sample-rate-as-a-float.patch
          ];
        });
        # 0.7.0's software ISP indexes past its gamma table when a camera's
        # black level is not set yet, as on a switch to another sensor: it
        # crashed WirePlumber, and every camera after the first gave black.
        # Fixed in 0.7.2 (7d650a23, "Fix black level handling in CPU ISP").
        libcamera = prev.libcamera.overrideAttrs (old: {
          version = "0.7.2";
          src = old.src.override {
            rev = "v0.7.2";
            hash = "sha256-vhFkeT1j2KKm+CVvGrtH5BEYJSEdaX7N7DRdA0a9EWk=";
          };
          # Without a helper the software ISP takes the raw gain code as the
          # gain and guesses the black level from each frame.
          patches = (old.patches or [ ]) ++ [
            ./patches/libcamera-add-imx576-and-imx582-sensor-helpers.patch
          ];
          # The package enables every feature, and 0.7.2 has more: the flags
          # newer nixpkgs sets for them (libcamera 0.8.0's package).
          # libGL: the software ISP debayers on the GPU (EGL, GLES 3). Its CPU
          # debayer crops the output size from the middle of the sensor frame,
          # so a 1280x720 stream from the 4000x2256 mode was a 3x zoom; the GPU
          # one scales the whole frame.
          buildInputs = old.buildInputs ++ [
            final.libyuv
            final.libGL
          ];
          mesonFlags = old.mesonFlags ++ [
            "-Dlibdw=disabled"
            "-Dcam-jpeg=disabled"
            "-Dcam-output-sdl2=disabled"
            "-Dapps-output-dng=disabled"
            "-Dsoftisp-gpu=enabled"
          ];
        });
        # In 0.5.15 a role loopback's output takes another role sink while
        # the card switches profile (a call), and the removed link stays the
        # role policy's priority link: every Media and Ringer stream after
        # it stays corked and unlinked, so the browser played nothing
        # (croshome#71). Fixed in 0.5.16 (055c0d5d) and 0.5.19 (ade3b3ef,
        # bdc17eb2); 0.5.21 is the release newer nixpkgs builds.
        wireplumber = prev.wireplumber.overrideAttrs {
          version = "0.5.21";
          src = final.fetchFromGitLab {
            domain = "gitlab.freedesktop.org";
            owner = "pipewire";
            repo = "wireplumber";
            tag = "0.5.21";
            hash = "sha256-PhSQUk+SmN912q4hhYcXvLdCzZyXeudV1kKrCxepFUA=";
          };
        };
        waydroid = prev.waydroid.overrideAttrs (old: {
          patches = (old.patches or [ ]) ++ [
            ./patches/waydroid-hide-the-host-boot-mode.patch
            ./patches/waydroid-leave-video-permissions-to-udev.patch
            ./patches/waydroid-bind-the-nci-raw-devices.patch
            ./patches/waydroid-wait-for-boot-before-launch.patch
          ];
        });
        # From nixpkgs after this pin (pkgs/by-name).
        # Mobile NixOS's own qrtr (2020) has no pkg-config file; only 81voltd
        # gets the newer one, the modem services keep theirs.
        "81voltd" = final.callPackage ./pkgs/81voltd.nix {
          qrtr = final.callPackage ./pkgs/qrtr.nix { };
        };
        q6voiced = final.callPackage ./pkgs/q6voiced.nix { };
      })
    ];

    users.users."${defaultUserName}" = {
      isNormalUser = true;
      # The lock-screen PIN on a fresh install. This repository is public,
      # so change it on the phone with `passwd`.
      initialPassword = "1234";
      extraGroups = [
        "dialout"
        "feedbackd"
        "networkmanager"
        "video"
        "wheel"
      ];
      openssh.authorizedKeys.keys = [
        "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIF4AwtWUz3usygb2J6owsUJs4X2yTchIGZyI+VDE76tF"
      ];
    };

    # Domicile is the desktop (./domicile.nix). This is the phone's
    # plumbing, which mobile.plasma-mobile set before domicile replaced it.
    mobile.beautification = {
      silentBoot = lib.mkDefault true;
      splash = lib.mkDefault true;
    };
    hardware.bluetooth.enable = true;
    networking.networkmanager.enable = true;
    networking.wireless.enable = lib.mkDefault false;
    networking.modemmanager.enable = true;
    # Mobile data on 3 SE (Hallon rides it). The modem's own profile list
    # has no 3 SE entry, so the APN is set here, not auto-configured.
    networking.networkmanager.ensureProfiles.profiles.tre = {
      connection = {
        id = "tre";
        type = "gsm";
        autoconnect = true;
      };
      gsm = {
        apn = "DATA.TRE.SE";
        auto-config = false;
      };
      ipv4.method = "auto";
      ipv6.method = "auto";
    };
    # VoLTE: the modem's IMS stack asks the host for its `ims` bearer over
    # the QMI IMS Data service (770); 81voltd answers it through
    # ModemManager. The active H3G SE profile already enables IMS.
    systemd.services."81voltd" = {
      description = "IMS Data service on QMI/QRTR";
      after = [ "ModemManager.service" ];
      bindsTo = [ "ModemManager.service" ];
      wantedBy = [ "ModemManager.service" ];
      environment.G_MESSAGES_DEBUG = "all";
      serviceConfig = {
        ExecStart = lib.getExe pkgs."81voltd";
        Restart = "on-failure";
      };
    };
    # Call audio stays inside the ADSP; q6voiced holds the VoiceMMode1 PCM
    # open while ModemManager reports a call, which starts the stream.
    systemd.services.q6voiced = {
      description = "q6voice call audio routing";
      after = [ "ModemManager.service" ];
      wantedBy = [ "multi-user.target" ];
      serviceConfig = {
        ExecStart = "${lib.getExe pkgs.q6voiced} hw:0,2";
        Restart = "always";
        RestartSec = 1;
        DynamicUser = true;
        SupplementaryGroups = [ "audio" ];
        Environment = "HOME=/";
      };
    };
    services.pipewire.enable = lib.mkDefault true;
    # The camera portal hands a PipeWire fd to the engine before WirePlumber
    # sets its permissions, so the engine's first listing saw no camera and
    # a page's getUserMedia got NotFoundError. WirePlumber ungates (0.5.15 on);
    # the daemon gates from c5083e7f, in master only as of 1.6.12. The
    # daemon alone takes it, as for ModemManager above.
    services.pipewire.package = pkgs.pipewire.overrideAttrs (old: {
      patches = (old.patches or [ ]) ++ [
        ./patches/pipewire-gate-portal-clients-on-stolen-fd-reconnect.patch
      ];
    });
    services.pipewire.wireplumber.configPackages = [
      (pkgs.writeTextDir "share/wireplumber/wireplumber.conf.d/90-media-roles.conf" (
        builtins.readFile ./wireplumber-media-roles.conf
      ))
      (pkgs.writeTextDir "share/wireplumber/wireplumber.conf.d/90-cameras.conf" (
        builtins.readFile ./wireplumber-cameras.conf
      ))
    ];
    services.pulseaudio.enable = lib.mkDefault false;
    powerManagement.enable = true;
    # The kernel starts on "performance", which holds both clusters at full
    # clock; schedutil follows the load.
    powerManagement.cpuFreqGovernor = "schedutil";
    services.upower.enable = true;
    services.libinput.enable = true;
    # Haptics; feedbackd keeps its profile in GSettings, which needs dconf.
    programs.feedbackd.enable = true;
    programs.dconf.enable = true;
    # The shell writes ~/.config/feedbackd/themes/domicile.json: each kind
    # of vibration at its own strength over feedbackd's default theme.
    programs.dconf.profiles.user.databases = [
      { settings."org/sigxcpu/feedbackd".theme = "domicile"; }
    ];
    services.dbus.packages = [
      # Call audio routing, D-Bus activated.
      pkgs.callaudiod
      # The Waydroid session, started by the first Android app (see below).
      (pkgs.writeTextDir "share/dbus-1/services/id.waydro.Session.service" ''
        [D-BUS Service]
        Name=id.waydro.Session
        Exec=${pkgs.coreutils}/bin/false
        SystemdService=waydroid-session.service
      '')
    ];
    # alsa-lib's compiled-in ucm2 dir is its own store path, so the device
    # port's Fairphone/fp4 profile is invisible and PipeWire falls back to
    # Dummy Output without this.
    environment.sessionVariables.ALSA_CONFIG_UCM2 = "/run/current-system/sw/share/alsa/ucm2";
    # The UCM profiles live under /share.
    environment.pathsToLink = [ "/share" ];

    # Stage-2 device firmware (modem, wifi, venus, adreno zap shader).
    # Without the zap blob the GPU fails hw init and kwin has no EGL.
    # wireless-regdb provides regulatory.db; without it cfg80211 has no
    # regulatory database and wifi scans find nothing.
    hardware.firmware = [
      config.mobile.device.firmware
      pkgs.wireless-regdb
    ];

    # Boot menu with auto-boot: show the menu on every boot, booting
    # the default generation after 15s. Selecting anything stops the
    # countdown for manual selection.
    mobile.boot.stage-1.bootMenu.timeout = 15;

    # Iteration over USB: adbd in stage-1 and stage-2, so
    # `adb reboot bootloader` + `fastboot boot` just works.
    mobile.adbd.enable = true;

    # Untethered operation: sshd + mDNS so generations go over
    # wifi and the phone needs no USB. lillecarl has NOPASSWD sudo
    # (deliberate hack for remote activation).
    services.openssh = {
      enable = true;
      # The PIN above is public and wheel has NOPASSWD sudo.
      settings.PasswordAuthentication = false;
      settings.KbdInteractiveAuthentication = false;
    };
    networking.firewall.allowedTCPPorts = [ 22 ];
    services.avahi = {
      enable = true;
      nssmdns4 = true;
      publish = {
        enable = true;
        addresses = true;
      };
    };
    security.sudo.wheelNeedsPassword = false;

    # eSIM: the modem only speaks QRTR, and nixpkgs builds lpac without
    # its QMI-over-QRTR backend. The eUICC sits on UIM slot 2; slot 1 is
    # the physical SIM tray. Verified: `lpac chip info` reads the EID.
    environment.variables = {
      LPAC_APDU = "qmi_qrtr";
      LPAC_APDU_QMI_UIM_SLOT = "2";
    };
    # The modem opens no session on the eSIM at boot, so ModemManager finds
    # "sim-missing". esim-select binds the eSIM's USIM first.
    systemd.services.esim-select = {
      description = "Make the modem use the eSIM";
      wants = [ "modem-boot.service" ];
      after = [ "modem-boot.service" ];
      before = [ "ModemManager.service" ];
      path = [ pkgs.libqmi ];
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        ExecStart = lib.getExe (
          pkgs.writers.writePython3Bin "esim-select" {
            flakeIgnore = [ "E501" "W503" ];
          } (builtins.readFile ./esim_select.py)
        );
      };
    };
    # nixpkgs starts ModemManager only when a D-Bus client asks, and here
    # none does.
    systemd.services.ModemManager = {
      wantedBy = [ "multi-user.target" ];
      wants = [ "esim-select.service" ];
      after = [ "esim-select.service" ];
    };

    # Audio debugging (amixer/aplay/speaker-test).
    environment.systemPackages = with pkgs; [
      (lpac.overrideAttrs (old: {
        cmakeFlags = old.cmakeFlags ++ [ (lib.cmakeBool "LPAC_WITH_APDU_QMI_QRTR" true) ];
        buildInputs = old.buildInputs ++ [ libqrtr-glib ];
      }))
      alsa-utils
      libgpiod # gpioinfo/gpioget/gpioset: poke himax reset/irq lines
      # media-ctl, v4l2-ctl: CAMSS topology + capture. No Qt GUI apps.
      (v4l-utils.override { withGUI = false; })
      i2c-tools # i2cget/i2cset/i2ctransfer: poke I2C chips directly
      neard # nfctool: poll the ST21NFCD over the kernel NFC netlink API
      mobile-nixos.fdt-forward # rebuild stage-0's kexec DTB for tests
      hexagonrpc # hexagonrpcd: ADSP sensorspd server
      libssc # SSC client lib; iio-sensor-proxy already links it
    ];

    # The speaker route (QUIN_MI2S_RX <- MultiMedia1) is set only by the
    # UCM HiFi verb. A PCM opened before it (WirePlumber probing, Pro
    # Audio) logs "no backend DAIs enabled". Restoring the saved mixer
    # state when the card appears sets the route before that.
    hardware.alsa.enablePersistence = true;

    # Without a country, cfg80211 keeps the world domain: passive scan
    # and 20 dBm on 5 GHz.
    boot.kernelParams = [
      "cfg80211.ieee80211_regdom=SE"
    ];

    # Unattended kexec experiments: a test boot with `fp4.autoreboot` on
    # its cmdline saves its logs and reboots, so a boot without USB or
    # display recovers without a power-button press. The flag file arms
    # one such boot when the cmdline is not ours, e.g. a test stage-0.
    systemd.services.fp4-autoreboot = {
      unitConfig = {
        ConditionKernelCommandLine = "|fp4.autoreboot";
        ConditionPathExists = "|/nix/var/fp4-autoreboot-once";
      };
      wantedBy = [ "multi-user.target" ];
      serviceConfig.Type = "oneshot";
      path = [ pkgs.util-linux ];
      script = ''
        rm -f /nix/var/fp4-autoreboot-once
        sleep 120
        d=/nix/var/log/autoreboot/$(date +%s)
        mkdir -p "$d"
        dmesg > "$d/dmesg"
        journalctl -b -o short-monotonic > "$d/journal"
        cp /sys/firmware/fdt "$d/fdt"
        sync
        systemctl reboot
      '';
    };

    # The hardware watchdog resets the phone when a reboot hangs for 30 s,
    # not after systemd's default of 10 minutes.
    systemd.settings.Manager.RebootWatchdogSec = "30s";
    # Stage-1 arms the watchdog before switch_root, and systemd must take
    # it over within 30 s, or the phone resets (notes/todo/kexec.md, "Boot
    # watchdog"). Keep the two together.
    systemd.settings.Manager.RuntimeWatchdogSec = "30s";
    mobile.boot.stage-1.tasks = [ ./boot-watchdog.rb ];

    # Location stack: ModemManager already feeds GPS; geoclue2
    # exposes it to apps over D-Bus.
    services.geoclue2.enable = true;

    # Only Domicile, its apps and Waydroid show as apps: no NixOS manual entry.
    documentation.nixos.enable = false;

    # The shell's icons are Nerd Font glyphs, and the lock and greeter
    # name Hack Nerd Font; the desktops get both through home-manager.
    fonts.packages = [
      pkgs.nerd-fonts.hack
      pkgs.noto-fonts-color-emoji
    ];

    # Waydroid (GAPPS): container service from the NixOS module,
    # image download + session automated below. No kernel changes
    # needed: binder/binderfs/PSI already in the FP4 kernel.
    virtualisation.waydroid.enable = true;

    # The container manager starts waydroid-sensord when it is on PATH.
    # Without it, Android gets a stub sensors HAL: no accelerometer, so
    # apps never rotate and cameras write no EXIF orientation.
    # With sensord on PATH, the manager's stop runs `pidof waydroid-sensord`.
    # Without procps that raises, the stop skips forgetting the session, and
    # every later login gets "Already tracking a session": no Android until
    # the container restarts.
    systemd.services.waydroid-container.path = [
      (pkgs.callPackage ./waydroid-sensord.nix { })
      pkgs.procps
    ];

    # The document portal mounts /run/user/UID/doc through fusermount3's
    # setuid wrapper; without it the portal fails at every start (#18).
    programs.fuse.enable = true;
    # The desktop portal does not reconnect to a restarted PipeWire, so
    # the camera stays unreachable until the portal restarts too (#18).
    systemd.user.services.xdg-desktop-portal.partOf = [ "pipewire.service" ];

    # One-shot image setup: downloads GAPPS system+vendor images
    # (~1.5GB over wifi) on first boot, no-ops after. `-f` avoids
    # the interactive prompt; requires network (wifi/NM online).
    # Android starts when an Android app opens, not at login: an idle Android
    # costs CPU and heat (#17). `waydroid app launch` first looks the session
    # up on D-Bus, which starts this unit (services.dbus.packages above); with no D-Bus file it would start a
    # session of its own, outside systemd. The first app waits ~25 s for
    # Android, and waydroid waits for it.
    systemd.user.services.waydroid-session = {
      description = "Waydroid session";
      after = [ "graphical-session.target" ];
      partOf = [ "graphical-session.target" ];
      # Every user gets the unit; the greeter's desk must not hold Android.
      unitConfig.ConditionUser = defaultUserName;
      serviceConfig = {
        Type = "dbus";
        BusName = "id.waydro.Session";
        ExecStart = "${pkgs.waydroid}/bin/waydroid session start";
        Restart = "on-failure";
        RestartSec = 10;
      };
    };

    systemd.services.waydroid-init = {      description = "Download Waydroid GAPPS images on first boot";
      after = [ "network-online.target" "waydroid-container.service" ];
      wants = [ "network-online.target" ];
      wantedBy = [ "multi-user.target" ];
      unitConfig.ConditionPathExists = "!/var/lib/waydroid/waydroid_base.prop";
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
      };
      script = ''
        ${pkgs.waydroid}/bin/waydroid init -s GAPPS -f
      '';
    };

    # The phone shell's Back/Home/Recents bar replaces Android's own:
    # qemu.hw.mainkeys=1 hides it. Waydroid copies waydroid.cfg's
    # [properties] into waydroid_base.prop only on init or upgrade.
    # persist.waydroid.suspend=false: Android asks to sleep 60 s after its
    # last input, and Waydroid then freezes the container. A launch thaws it,
    # but Android asks again at once and is frozen again in the same second
    # (seen 2026-12-11). After an 85-minute freeze, system_server hung and
    # Android's watchdog restarted it. The composer that came back had no task
    # service, so a closed app's window stayed open as a black window
    # (Lillecarl/domicile#65).
    # debug.renderengine.backend=gles: Mesa's GBM cannot allocate YUV, so a
    # camera preview or video buffer reaches SurfaceFlinger as a 1-plane
    # blob it cannot texture. Skia's RenderEngine then aborts SurfaceFlinger
    # ("Unable to generate SkImage", waydroid/waydroid#2510); GLES skips the
    # layer, so the preview is black but apps still get their frames (BankID
    # read a QR code, 2026-12-17). The fix is minigbm PR #4 in a vendor image.
    systemd.services.waydroid-properties = {
      description = "Apply Waydroid's Android properties";
      before = [ "waydroid-container.service" ];
      requiredBy = [ "waydroid-container.service" ];
      unitConfig.ConditionPathExists = "/var/lib/waydroid/waydroid.cfg";
      serviceConfig.Type = "oneshot";
      script = ''
        ${lib.getExe pkgs.crudini} --set /var/lib/waydroid/waydroid.cfg properties qemu.hw.mainkeys 1
        ${lib.getExe pkgs.crudini} --set /var/lib/waydroid/waydroid.cfg properties persist.waydroid.suspend false
        ${lib.getExe pkgs.crudini} --set /var/lib/waydroid/waydroid.cfg properties debug.renderengine.backend gles
        ${pkgs.waydroid}/bin/waydroid upgrade --offline
      '';
    };

    # Auto-brightness belongs to KWin (6.7+), which reads the same
    # SensorProxy lux and knows when the display is off. A loop that
    # writes the sysfs backlight relights it after PowerDevil blanks
    # it. KWin's switch is `automaticBrightness` per output
    # in ~/.config/kwinoutputconfig.json (runtime state, not Nix).

    # Bluetooth factory address: the WCN399x has no valid default
    # BDADDR, so the kernel leaves hci0 UNCONFIGURED (invisible to
    # BlueZ, EOPNOTSUPP on power-up) until userspace sets one. The
    # factory address lives in persist (`t2m_param/bt_macaddr`); mount
    # it read-only and apply it when hci0 appears.
    fileSystems."/persist" = {
      device = "/dev/disk/by-partlabel/persist";
      fsType = "ext4";
      options = [ "ro" "nofail" "x-systemd.device-timeout=10s" ];
    };

    # Sensor stack (Nura recipe: SSC via ADSP, not IIO drivers):
    # hexagonrpcd serves sensorspd on fastrpc-adsp, libssc +
    # iio-sensor-proxy expose accel/mag/light/prox over D-Bus.
    hardware.sensor.iio.enable = true;

    users.users.fastrpc = {
      isSystemUser = true;
      group = "fastrpc";
    };
    users.groups.fastrpc = { };

    # Accel mount matrix for this device (from Nura
    # device-fairphone-fp4 `81-libssc-fairphone-fp4.rules`).
    # ssc-accel/ssc-proximity: upstream only tags light+compass
    # for fastrpc-adsp, but the SNS publishes accel/prox too
    # (rotation vector works, which needs accel+gyro fusion).
    services.udev.extraRules = ''
      SUBSYSTEM=="misc", KERNEL=="fastrpc-*", ENV{ACCEL_MOUNT_MATRIX}+="-1, 0, 0; 0, -1, 0; 0, 0, -1"
      SUBSYSTEM=="misc", KERNEL=="fastrpc-*", GROUP="fastrpc", MODE="0660"
      SUBSYSTEM=="misc", KERNEL=="fastrpc-adsp*", ENV{IIO_SENSOR_PROXY_TYPE}+="ssc-accel ssc-proximity"
    '';

    # rmtfs serves DSP files through /rfs symlinks into persist.
    # Without them the ADSP has no sensor registry and the SNS
    # never starts (hexagonrpcd gets EPIPE on attach).
    systemd.services.rfs-links = {
      description = "Link DSP remote-fs paths into persist";
      after = [ "persist.mount" ];
      before = [ "rmtfs.service" "hexagonrpcd-adsp-sensorspd.service" ];
      wantedBy = [ "multi-user.target" ];
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
      };
      script = ''
        mkdir -p /rfs/msm
        for d in adsp cdsp mpss slpi; do
          ln -sfn /persist/rfs/msm/$d /rfs/msm/$d
        done
        ln -sfn /persist/rfs/shared /rfs/shared
      '';
    };

    # hexagonrpcd serves ADSP file requests (sensor registry, soc
    # info) from a host directory. Point it at a boot-generated
    # tree: registry copied from persist, socinfo left absent so
    # the SNS uses its defaults (explicit MTP guesses changed
    # nothing; defaults give light+compass+rotv).
    systemd.services.qcom-serve-root = {
      description = "Populate hexagonrpcd serve tree from persist";
      after = [ "persist.mount" ];
      before = [ "hexagonrpcd-adsp-sensorspd.service" ];
      wantedBy = [ "multi-user.target" ];
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
      };
      script = ''
        root=/var/lib/qcom-serve
        mkdir -p $root/sensors/registry $root/sensors/config
        cp -f /persist/sensors/registry/registry/* $root/sensors/registry/
        cp -f /persist/sensors/registry/sns_reg_config $root/sensors/sns_reg.conf
        chmod -R a+rX $root
      '';
    };

    systemd.services.hexagonrpcd-adsp-sensorspd = {
      description = "FastRPC server for Qualcomm ADSP sensorspd";
      unitConfig = {
        ConditionPathExists = "/dev/fastrpc-adsp";
      };
      after = [
        "dev-fastrpc\\x2dadsp.device"
        "rfs-links.service"
        "qcom-serve-root.service"
      ];
      requires = [ "rfs-links.service" "qcom-serve-root.service" ];
      wantedBy = [ "multi-user.target" ];
      serviceConfig = {
        ExecStart = "${pkgs.hexagonrpc}/bin/hexagonrpcd -f /dev/fastrpc-adsp -d adsp -s -R /var/lib/qcom-serve";
        Restart = "always";
        RestartSec = 3;
        User = "fastrpc";
        Group = "fastrpc";
      };
    };

    systemd.services.bt-addr = {
      description = "Set Bluetooth address from factory persist data";
      bindsTo = [ "sys-subsystem-bluetooth-devices-hci0.device" ];
      after = [ "bluetooth.service" "persist.mount" ];
      wantedBy = [ "multi-user.target" ];
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
      };
      script = ''
        addr="$(tr -d '[:space:]' < /persist/t2m_param/bt_macaddr)"
        # hci0.device appears before QCA firmware setup completes, and
        # mgmt rejects the address until the HCI device registers.
        # Poll until the set succeeds (firmware takes ~30s).
        for _ in $(seq 1 90); do
          if ${pkgs.bluez}/bin/btmgmt public-addr "$addr" 2>/dev/null; then
            break
          fi
          # Already configured (re-switch into a live system): done.
          if ${pkgs.bluez}/bin/btmgmt info 2>/dev/null | grep -qi "$addr"; then
            break
          fi
          sleep 1
        done
        ${pkgs.bluez}/bin/btmgmt power on
      '';
    };

    # ath10k finds no factory address and picks a random one. The
    # bootloader passes the factory address as WifiMac on the cmdline
    # (forwarded by stage-0); apply it before NetworkManager brings
    # the interface up, like bt-addr does for Bluetooth.
    systemd.services.wifi-addr = {
      description = "Set Wi-Fi address from the bootloader factory value";
      bindsTo = [ "sys-subsystem-net-devices-wlan0.device" ];
      before = [ "NetworkManager.service" ];
      wantedBy = [ "multi-user.target" ];
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
      };
      script = ''
        addr=""
        for tok in $(cat /proc/cmdline); do
          case "$tok" in WifiMac=*) addr="''${tok#WifiMac=}";; esac
        done
        [ -n "$addr" ] || exit 0
        for _ in $(seq 1 30); do
          cur="$(${pkgs.iproute2}/bin/ip -o link show wlan0 2>/dev/null | grep -o 'link/ether [0-9a-f:]*' | cut -d' ' -f2 || true)"
          if [ "''${cur^^}" = "''${addr^^}" ]; then
            break
          fi
          ${pkgs.iproute2}/bin/ip link set dev wlan0 down 2>/dev/null || true
          ${pkgs.iproute2}/bin/ip link set dev wlan0 address "$addr" 2>/dev/null || true
          sleep 1
        done
      '';
    };
  };
}
