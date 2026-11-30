# shitbox's fans: pyfan (pkgs/pyfan, findings in its README).
#
# One air volume, no zones: the case fans answer to every heat source, the
# CPU fan to the CPU. pwm5 (CPU_OPT, empty) and pwm6 (AIO_PUMP) stay with
# the BIOS. The curves and r_total are first estimates; the step tests in
# the README replace them.
{ ... }:

let
  rtx = "0000:09:00.0";
in
{
  services.pyfan = {
    enable = true;
    settings = {
      chip = "nct6798";
      interval = 2;
      smoothing = 10;
      fans = [
        {
          name = "cpu";
          pwms = [ 2 ]; # CPU_FAN, NF-A9
          tach."2" = 300;
          floor = 30;
          up_rate = 1;
          down_rate = 0.25;
          down_delay = 60;
          sensors = [
            {
              name = "tctl";
              source = "hwmon:k10temp/Tctl";
              # About the heatsink's τ. Live run 2026-11-30: with the global
              # 10 s, 20-30 s bursts from background work moved this fan
              # 36 -> 45 % and back.
              smoothing = 60;
              curve = [
                [ 50 30 ]
                [ 65 45 ]
                [ 75 70 ]
                [ 85 100 ]
              ];
              crit = 95;
              predict = {
                power = [ "rapl:package-0" ];
                inlet = "hwmon:nct6798/SYSTIN";
                target = 80;
                capacity = 350; # NH-U9S, estimated from its spec sheet
                # One measured point: stress-ng on 12 threads, 52-54 W
                # package, SYSTIN about 40 °C, CPU_FAN at 68-69 %: Tctl
                # settled at 74.5 °C, so 0.65 K/W (live run 2026-11-30).
                # The other points are that one scaled; the step test
                # replaces them.
                r_total = [
                  [ 20 0.95 ]
                  [ 40 0.8 ]
                  [ 69 0.65 ]
                  [ 100 0.6 ]
                ];
              };
            }
          ];
        }
        {
          name = "case";
          pwms = [
            1 # CHA_FAN1
            3 # CHA_FAN2
            4 # CHA_FAN3, no tach
          ];
          tach = {
            "1" = 300;
            "3" = 300;
          };
          floor = 35;
          up_rate = 0.5;
          down_rate = 0.2;
          down_delay = 120;
          sensors = [
            {
              name = "rtx";
              source = "gpu:${rtx}";
              curve = [
                [ 55 35 ]
                [ 70 60 ]
                [ 80 100 ]
              ];
              crit = 90;
              # Unreadable while the VM owns it, which is when it games.
              required = false;
              missing = 60;
            }
            {
              name = "arc";
              source = "hwmon:i915/temp1";
              curve = [
                [ 60 35 ]
                [ 80 60 ]
                [ 90 100 ]
              ];
            }
            {
              name = "disks";
              source = "hwmon:drivetemp/temp1";
              # SATA SSDs (2x Samsung PM863a, Intel D3-S4610), rated 0-70 °C.
              # At 45 °C they held the case fans near 50 % for nothing
              # (GPU load test, 2026-11-30).
              curve = [
                [ 55 35 ]
                [ 65 60 ]
                [ 70 100 ]
              ];
              required = false;
              missing = 35;
            }
            {
              name = "board";
              source = "hwmon:nct6798/SYSTIN";
              curve = [
                [ 40 35 ]
                [ 48 60 ]
                [ 55 100 ]
              ];
            }
            {
              name = "cpu-heat";
              source = "hwmon:k10temp/Tctl";
              smoothing = 60;
              curve = [
                [ 60 35 ]
                [ 85 60 ]
              ];
            }
          ];
        }
      ];
    };
  };
}
