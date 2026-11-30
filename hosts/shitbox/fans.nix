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
    enable = false; # until the first live run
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
                # Estimate: a 5600X at 76 W PPT reaches about 80 °C from
                # 35 °C case air at a low duty. Measure with the step test.
                r_total = [
                  [ 20 0.75 ]
                  [ 40 0.6 ]
                  [ 60 0.52 ]
                  [ 100 0.45 ]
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
              curve = [
                [ 45 35 ]
                [ 55 70 ]
                [ 60 100 ]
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
