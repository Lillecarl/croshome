# The stand-in session: everything in it comes from cache.nixos.org.
{
  lib,
  pkgs,
  ...
}:
let
  # Mod is Command: QEMU hands it to the guest while the window holds the grab.
  niriConfig = pkgs.writeTextFile {
    name = "niri-macdesk.kdl";
    checkPhase = ''
      ${lib.getExe pkgs.niri} validate --config "$target"
    '';
    text = ''
      input {
          mouse {
              natural-scroll
          }
      }
      output "Virtual-1" {
          scale 2
      }
      hotkey-overlay {
          skip-at-startup
      }
      prefer-no-csd
      spawn-at-startup "${lib.getExe pkgs.foot}"

      binds {
          Mod+Return { spawn "${lib.getExe pkgs.foot}"; }
          Mod+D { spawn "${lib.getExe pkgs.fuzzel}"; }
          Mod+Shift+Slash { show-hotkey-overlay; }
          Mod+Shift+Q { close-window; }
          Mod+Shift+E { spawn "systemctl" "poweroff"; }
          Mod+F { maximize-column; }
          Mod+Shift+F { fullscreen-window; }
          Mod+R { switch-preset-column-width; }
          Mod+O { toggle-overview; }
          Mod+Left { focus-column-left; }
          Mod+Right { focus-column-right; }
          Mod+Down { focus-window-or-workspace-down; }
          Mod+Up { focus-window-or-workspace-up; }
          Mod+Shift+Left { move-column-left; }
          Mod+Shift+Right { move-column-right; }
          Mod+Shift+Down { move-window-down-or-to-workspace-down; }
          Mod+Shift+Up { move-window-up-or-to-workspace-up; }
      }
    '';
  };
in
{
  programs.niri.enable = true;
  macdesk.session = "${lib.getExe pkgs.niri} --session --config ${niriConfig}";
}
