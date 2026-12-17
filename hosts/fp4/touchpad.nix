{ pkgs, ... }:

let
  # The shell's touchpad mode runs `sudo -n fp4-touchpad run --mode ptp|apple`
  # and closes its stdin to end it; wheel has NOPASSWD sudo.
  touchpad = pkgs.writers.writePython3Bin "fp4-touchpad" {
    # ruff formats it; these flake8 rules disagree with ruff's style.
    flakeIgnore = [
      "E203"
      "E501"
      "E704"
      "W503"
    ];
  } (builtins.readFile ./touchpad.py);
in
{
  environment.systemPackages = [ touchpad ];
  system.build.fp4Touchpad = touchpad;
}
