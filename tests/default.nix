# vivarium tests of this configuration's own modules.
#
#   nix build --file . tests.boot-guard              # the verdict
#   vivarium run tests.boot-guard --out DIR --break-on-failure --until-pause
{
  mkTest,
  inputs,
  waydroid,
}:
{
  ai-reboot-kexec = import ./ai-reboot-kexec { inherit mkTest; };
  boot-guard = import ./boot-guard { inherit mkTest; };
  domicile-android = import ./domicile-android { inherit inputs waydroid; };
  domicile-android-gpu = import ./domicile-android {
    inherit inputs waydroid;
    gpu = true;
  };
  domicile-greeter = import ./domicile-greeter { inherit mkTest inputs; };
  initrd-remote = import ./initrd-remote { inherit mkTest; };
  plugd = import ./plugd { inherit mkTest; };
  remapper = import ./remapper { inherit mkTest; };
  waydroid = import ./waydroid { inherit mkTest waydroid; };
}
