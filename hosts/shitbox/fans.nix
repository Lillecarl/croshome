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
          # Sweep 2026-11-30: 403 RPM at 20 %, 269 at 15 %, stopped at 10 %,
          # restarts at 12.5 %. Stopped at idle, Tctl rose 45 -> 68 °C in
          # about a minute, so this fan never stops.
          tach."2" = 250;
          floor = 20;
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
          # Sweep 2026-11-30: 1100 RPM at 100 %, 413-445 at 35 %, stopped
          # below 20 %, and they need 27.5-32.5 % to start again. Stopped
          # for 10 minutes at idle, everything rose 1-3 °C and levelled
          # (README), so they stop at idle: no air moved, no dust drawn.
          floor = 35;
          idle_stop = true;
          start = 40;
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
              # SYSTIN reached 41 °C after 10 minutes with the case fans
              # stopped at idle. Starting at 45 keeps them stopped until 45,
              # and lets them stop again at 42 (the 3 °C margin).
              curve = [
                [ 45 35 ]
                [ 50 60 ]
                [ 55 100 ]
              ];
            }
            {
              name = "cpu-heat";
              source = "hwmon:k10temp/Tctl";
              smoothing = 60;
              # Background builds hold Tctl at a median of 59 °C, 90th percentile
              # 64 °C. A start at 60 kept the case fans at 40 % for 30 minutes
              # (2026-12-01), so they start at 65 °C.
              curve = [
                [ 65 35 ]
                [ 85 60 ]
              ];
            }
          ];
        }
      ];
    };
  };
}
