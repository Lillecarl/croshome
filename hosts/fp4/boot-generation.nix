# A boot.img that boots one chosen generation, for `fastboot boot`:
#
#  $ nix build --file hosts/fp4/boot-generation.nix --argstr generation 113
#  $ fastboot boot result
#
# Stage-0 kexecs into the generation that `mobile-nixos.generation=`
# names on its own cmdline (boot/init/tasks/switch_root.rb). Nothing is
# flashed, and the system profile keeps pointing where it did.
{ generation }:
let
  inherit (import ../..) fp4;
  bootimg = fp4.config.mobile.outputs.android.android-bootimg;
  path =
    if builtins.match "[0-9]+" generation != null then
      "/nix/var/nix/profiles/system-${generation}-link"
    else
      generation;
  # bootimg.nix passes the cmdline as `--cmdline       "..."`. The first
  # `mobile-nixos.generation=` wins, so the token goes in front.
  anchor = ''--cmdline       "'';
in
assert builtins.match ".*${anchor}.*" bootimg.buildCommand != null;
bootimg.overrideAttrs (old: {
  name = "${old.name}-generation";
  buildCommand = builtins.replaceStrings [ anchor ] [
    "${anchor}mobile-nixos.generation=${path} "
  ] old.buildCommand;
})
