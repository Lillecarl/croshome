# Domicile as greetd's greeter: the login screen is a domicile desktop whose
# shell is ./domicile-greeter.js, built from ~/Code/domicile-svelte/desktop/greeter
# (`bun run build`, then copy desktop/greeter/dist/greeter.js here). greetd ends it
# once the session is ready, so the greeter and the session never run at once.
#
# Not in ./default.nix: it sets `programs.domicile`, which exists only beside
# domicile's own module, so a host imports both.
{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.services.domicile-greeter;
in
{
  options.services.domicile-greeter = {
    enable = lib.mkEnableOption "domicile as greetd's login screen";

    shell = lib.mkOption {
      type = lib.types.path;
      default = ./domicile-greeter.js;
      description = "The greeter's shell page.";
    };

    command = lib.mkOption {
      type = lib.types.nonEmptyListOf lib.types.str;
      example = [
        "domicile"
        "/etc/domicile/shell.js"
      ];
      description = ''
        What greetd runs once the person is in. greetd joins it with spaces,
        unquoted, into a `/bin/sh -c` line, so an argument with a space or
        a newline breaks: put such a command in a script.
      '';
    };

    env = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [ ];
      description = "`NAME=value` pairs added to the session's environment.";
    };

    debugEnv = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [ ];
      example = [ "DOMICILE_DEBUG_INSECURE=1" ];
      description = ''
        `NAME=value` pairs a "Debug mode" checkbox on the login screen adds
        to the session's environment. The checkbox starts unticked at every
        login. Empty: no checkbox.
      '';
    };

    settings = lib.mkOption {
      type = lib.types.attrsOf lib.types.anything;
      default = { };
      example.input.keyboard.keymaps = [
        {
          name = "Swedish";
          xkb_layout = "se";
        }
      ];
      description = ''
        The login screen's own domicile config, as `domicile.json` holds it.
        The greeter user has no home config, so its keymaps come from here.
      '';
    };

    username = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = null;
      description = "The user filled in, so the login screen starts at the passphrase.";
    };
  };

  config = lib.mkIf cfg.enable {
    programs.domicile.enable = true;

    services.greetd = {
      enable = true;
      settings.default_session = {
        user = "greeter";
        command = "${lib.getExe' config.programs.domicile.package "domicile"} ${cfg.shell} --config /etc/domicile-greeter-desk.json";
      };
    };

    # Chromium keeps its profile under the home; greetd's module gives the
    # greeter none. The domicile group lets its threads take priority.
    users.users.greeter = {
      home = "/var/lib/greeter";
      createHome = true;
      extraGroups = [ "domicile" ];
    };

    environment.etc."domicile-greeter.json".text = builtins.toJSON (
      {
        inherit (cfg) command env debugEnv;
      }
      // lib.optionalAttrs (cfg.username != null) { inherit (cfg) username; }
    );

    environment.etc."domicile-greeter-desk.json".text = builtins.toJSON cfg.settings;

    # The page reaches greetd's socket through socat.
    environment.systemPackages = [ pkgs.socat ];
  };
}
