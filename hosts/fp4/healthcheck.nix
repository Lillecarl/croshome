{ pkgs, ... }:

let
  fp4-healthcheck = pkgs.writeShellApplication {
    name = "fp4-healthcheck";
    runtimeInputs = with pkgs; [
      coreutils
      findutils
      gawk
      gnugrep
      gnused
      iproute2
      modemmanager
      qrtr
      systemd
      util-linux
    ];
    text = ''
      fails=0
      total=0

      check() {
        local name=$1 out
        total=$((total + 1))
        if out=$("c_$name" 2>&1); then
          printf 'PASS %-11s %s\n' "$name" "$out"
        else
          printf 'FAIL %-11s %s\n' "$name" "$out"
          fails=$((fails + 1))
        fi
      }

      exists() { [ -e "$1" ]; }

      c_dtb() {
        if exists /proc/device-tree/mobile-nixos,stage-0; then
          echo "generation DTB, handed over by stage-0"
        else
          echo "boot.img DTB: no mobile-nixos,stage-0 marker"
          return 1
        fi
      }

      c_memory() {
        local kb
        kb=$(awk '/^MemTotal/ { print $2 }' /proc/meminfo)
        echo "$((kb / 1024)) MiB"
        [ "$kb" -gt 5000000 ]
      }

      c_display() {
        local status dm
        status=$(cat /sys/class/drm/card0-DSI-1/status 2>/dev/null || echo missing)
        dm=$(systemctl is-active display-manager.service || true)
        echo "DSI-1 $status, display-manager $dm"
        [ "$status" = connected ] && [ "$dm" = active ]
      }

      c_gpu() {
        exists /dev/dri/renderD128 || { echo "no render node"; return 1; }
        if dmesg | grep -q "failed to load a630_sqe"; then
          echo "SQE firmware failed to load"
          return 1
        fi
        echo "render node, SQE firmware loaded"
      }

      input_device() {
        grep -q "^N: Name=\"$1\"" /proc/bus/input/devices
      }

      c_touch() {
        input_device himax-touchscreen && echo himax-touchscreen
      }

      c_haptics() {
        input_device aw8695-haptics && echo aw8695-haptics
      }

      c_thermal() {
        local zone bad=0 n=0
        for zone in /sys/class/thermal/thermal_zone*; do
          n=$((n + 1))
          cat "$zone/temp" >/dev/null 2>&1 || bad=$((bad + 1))
        done
        echo "$n zones, $bad unreadable"
        [ "$bad" -eq 0 ]
      }

      bound() {
        find "/sys/bus/i2c/drivers/$1" -maxdepth 1 -name '*-*' 2>/dev/null | wc -l
      }

      c_cameras() {
        local main front
        main=$(bound imx582)
        front=$(bound imx576)
        echo "imx582 x$main (want 2), imx576 x$front (want 1)"
        [ "$main" -eq 2 ] && [ "$front" -eq 1 ]
      }

      c_flash() {
        exists /sys/class/leds/white:flash && exists /sys/class/leds/yellow:flash &&
          echo "white and yellow flash LEDs"
      }

      c_nfc() {
        exists /sys/class/nfc/nfc0 && echo nfc0
      }

      c_wifi() {
        ip -o link show wlan0 2>/dev/null | grep -q 'state UP' && echo "wlan0 up"
      }

      c_bluetooth() {
        exists /sys/class/bluetooth/hci0 && echo hci0
      }

      c_usb() {
        local udc
        udc=$(cat /sys/kernel/config/usb_gadget/g1/UDC 2>/dev/null || true)
        echo "gadget UDC: ''${udc:-none}"
        [ -n "$udc" ]
      }

      c_remoteprocs() {
        local r line="" ok=0
        for r in /sys/class/remoteproc/remoteproc*; do
          line="$line $(cat "$r/name")=$(cat "$r/state")"
          [ "$(cat "$r/state")" = running ] || ok=1
        done
        echo "''${line# }"
        return $ok
      }

      # The ADSP is QRTR node 5. A first boot that stalls in GLINK starts
      # the firmware but announces nothing, and audio and sensors stay down.
      c_adsp() {
        local n
        n=$(qrtr-lookup | awk '$4 == 5' | wc -l)
        echo "$n QRTR services on the ADSP node"
        [ "$n" -gt 0 ]
      }

      c_sound() {
        if grep -q 'no soundcards' /proc/asound/cards; then
          echo "no ALSA card"
          return 1
        fi
        head -n1 /proc/asound/cards | sed 's/^ *//'
      }

      c_modem() {
        local m
        m=$(mmcli -L 2>/dev/null | grep -o '/Modem/[0-9]*' | head -n1 || true)
        echo "ModemManager: ''${m:-no modem}"
        [ -n "$m" ]
      }

      c_battery() {
        local cap
        cap=$(cat /sys/class/power_supply/qcom_qg/capacity 2>/dev/null) || {
          echo "qcom_qg capacity unreadable"
          return 1
        }
        echo "$cap %"
      }

      c_sensors() {
        local n
        n=$(find /sys/bus/iio/devices -maxdepth 1 -name 'iio:device*' | wc -l)
        echo "$n IIO devices, iio-sensor-proxy $(systemctl is-active iio-sensor-proxy.service || true)"
        [ "$n" -gt 0 ]
      }

      c_esim() {
        local lpac=/run/current-system/sw/bin/lpac
        [ -x "$lpac" ] || { echo "lpac missing"; return 1; }
        LPAC_APDU=qmi_qrtr LPAC_APDU_QMI_UIM_SLOT=2 timeout 30 "$lpac" chip info 2>/dev/null |
          grep -o '"eidValue":"[0-9]*"' || { echo "eUICC did not answer"; return 1; }
      }

      c_kernel() {
        # Waydroid's Android userspace writes to kmsg (init:,
        # libprocessgroup, ...); those lines are not kernel faults.
        echo "$(dmesg --level=emerg,alert,crit,err | grep -vcE 'init:|libprocessgroup|apexd|vold|logd|incfs|binder:|ueventd|LibBpf|linkerconfig|bpfloader|cgroup:') kernel error lines (see todo/kernel-log.md)"
      }

      for name in dtb memory display gpu touch haptics thermal cameras flash \
        nfc wifi bluetooth usb remoteprocs adsp sound modem battery sensors \
        esim kernel; do
        check "$name"
      done

      echo "$total checks, $fails failed"
      [ "$fails" -eq 0 ]
    '';
  };
in
{
  environment.systemPackages = [ fp4-healthcheck ];

  # Late in boot: remoteprocs, the modem and the session need time to
  # settle. The report also lands in /nix/var/log/fp4-health/.
  systemd.services.fp4-healthcheck = {
    description = "Fairphone 4 hardware health check";
    serviceConfig.Type = "oneshot";
    script = ''
      mkdir -p /nix/var/log/fp4-health
      log=/nix/var/log/fp4-health/$(date +%Y%m%d-%H%M%S).log
      rc=0
      ${fp4-healthcheck}/bin/fp4-healthcheck > "$log" 2>&1 || rc=$?
      ln -sfn "$log" /nix/var/log/fp4-health/latest
      cat "$log"
      exit "$rc"
    '';
  };

  systemd.timers.fp4-healthcheck = {
    wantedBy = [ "timers.target" ];
    timerConfig.OnBootSec = "3min";
  };
}
